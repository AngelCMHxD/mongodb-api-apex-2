from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pymongo import MongoClient, DESCENDING
from pymongo.errors import DuplicateKeyError, OperationFailure
from bson import ObjectId
from datetime import datetime, timezone, timedelta
from typing import Optional
import os
import uvicorn

app = FastAPI(title="API Wheels Alpes - Módulo Reputación NoSQL")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

client = MongoClient(os.environ["MONGO_URI"])
db = client[os.environ.get("MONGO_DB", "ISIS2304A18202620")]

perfiles_col = db["perfiles"]
viajes_col = db["viajes_completados"]
resenas_col = db["resenas"]
calificaciones_col = db["calificaciones"]

TZ_BOGOTA = timezone(timedelta(hours=-5))


def serializar_doc(doc: dict) -> dict:
    if "_id" in doc and isinstance(doc["_id"], ObjectId):
        doc["id"] = str(doc.pop("_id"))
    return doc


def validar_oid(id_str: str) -> ObjectId:
    if not ObjectId.is_valid(id_str):
        raise HTTPException(status_code=400, detail="ID de documento inválido")
    return ObjectId(id_str)


def parsear_fecha_colombia(fecha_str: str, fin_exclusivo: bool = False) -> datetime:
    if len(fecha_str) == 10:
        dt = datetime.strptime(fecha_str, "%Y-%m-%d").replace(tzinfo=TZ_BOGOTA)
        return dt + timedelta(days=1) if fin_exclusivo else dt
    dt = datetime.fromisoformat(fecha_str)
    return dt if dt.tzinfo else dt.replace(tzinfo=TZ_BOGOTA)


@app.get("/")
def inicio():
    return {"estado": "API Wheels Alpes funcionando correctamente", "base_datos": db.name}


@app.get("/perfiles")
def listar_perfiles(solo_conductores: bool = False, universidad: Optional[str] = None):
    filtro = {}
    if solo_conductores:
        filtro["conductor.activo"] = True
    if universidad:
        filtro["universidad"] = universidad
    docs = list(perfiles_col.find(filtro).sort("nombre", 1))
    items = []
    for d in docs:
        items.append({
            "documento": d["_id"],
            "nombre_completo": f"{d['nombre']} {d['apellidos']}",
            "nombre": d["nombre"],
            "apellidos": d["apellidos"],
            "universidad": d["universidad"],
            "es_conductor": "conductor" in d,
            "conductor_activo": d.get("conductor", {}).get("activo", False),
            "zona_tarifaria_origen": d.get("conductor", {}).get("zona_tarifaria_origen"),
        })
    return {"items": items}


@app.get("/perfiles/{documento}")
def obtener_perfil(documento: int):
    d = perfiles_col.find_one({"_id": documento})
    if not d:
        raise HTTPException(status_code=404, detail="Perfil no encontrado")
    return {
        "documento": d["_id"],
        "nombre_completo": f"{d['nombre']} {d['apellidos']}",
        "universidad": d["universidad"],
        "es_conductor": "conductor" in d,
        "conductor_activo": d.get("conductor", {}).get("activo", False),
        "zona_tarifaria_origen": d.get("conductor", {}).get("zona_tarifaria_origen"),
    }


@app.get("/pasajeros/{documento_pasajero}/viajes-pendientes-resena")
def viajes_pendientes_resena(documento_pasajero: int):
    viajes = list(viajes_col.find({"pasajeros": documento_pasajero}).sort("fecha_fin", DESCENDING))
    ya_resenados = {
        r["id_viaje"]
        for r in resenas_col.find({"documento_pasajero": documento_pasajero}, {"id_viaje": 1})
    }
    pendientes = []
    for v in viajes:
        if v["_id"] not in ya_resenados:
            cond = perfiles_col.find_one({"_id": v["documento_conductor"]})
            nombre_cond = f"{cond['nombre']} {cond['apellidos']}" if cond else str(v["documento_conductor"])
            pendientes.append({
                "id_viaje": v["_id"],
                "documento_conductor": v["documento_conductor"],
                "nombre_conductor": nombre_cond,
                "placa": v["placa"],
                "fecha_fin": v["fecha_fin"],
                "etiqueta": f"Viaje #{v['_id']} - {nombre_cond} ({v['placa']})",
            })
    return {"items": pendientes}


@app.get("/conductores/{documento_conductor}/viajes-pendientes-calificacion")
def viajes_pendientes_calificacion(documento_conductor: int):
    viajes = list(viajes_col.find({"documento_conductor": documento_conductor}).sort("fecha_fin", DESCENDING))
    ya_calificados = {
        (c["id_viaje"], c["documento_pasajero"])
        for c in calificaciones_col.find(
            {"documento_conductor": documento_conductor},
            {"id_viaje": 1, "documento_pasajero": 1},
        )
    }
    pendientes = []
    for v in viajes:
        for doc_pas in v.get("pasajeros", []):
            if (v["_id"], doc_pas) not in ya_calificados:
                pas = perfiles_col.find_one({"_id": doc_pas})
                nombre_pas = f"{pas['nombre']} {pas['apellidos']}" if pas else str(doc_pas)
                pendientes.append({
                    "id_viaje": v["_id"],
                    "documento_pasajero": doc_pas,
                    "nombre_pasajero": nombre_pas,
                    "placa": v["placa"],
                    "fecha_fin": v["fecha_fin"],
                    "etiqueta": f"Viaje #{v['_id']} - {nombre_pas}",
                })
    return {"items": pendientes}


@app.post("/resenas")
def crear_resena(datos: dict):
    id_viaje = int(datos["id_viaje"])
    doc_pasajero = int(datos["documento_pasajero"])
    calificacion = int(datos["calificacion"])
    comentario = str(datos.get("comentario", "")).strip()

    if not comentario:
        raise HTTPException(status_code=400, detail="El comentario es obligatorio")

    viaje = viajes_col.find_one({"_id": id_viaje, "pasajeros": doc_pasajero})
    if not viaje:
        raise HTTPException(
            status_code=400,
            detail="No existe un recorrido completado en el que ambos hayan participado",
        )

    pasajero = perfiles_col.find_one({"_id": doc_pasajero})
    nombre_pasajero = (
        f"{pasajero['nombre']} {pasajero['apellidos']}"
        if pasajero
        else str(datos.get("nombre_pasajero", "")).strip()
    )

    nuevo_doc = {
        "id_viaje": id_viaje,
        "documento_pasajero": doc_pasajero,
        "nombre_pasajero": nombre_pasajero,
        "documento_conductor": int(viaje["documento_conductor"]),
        "calificacion": calificacion,
        "comentario": comentario,
        "fecha_creacion": datetime.now(timezone.utc),
        "estado": "publicada",
        "utilidad": 0,
    }

    try:
        res = resenas_col.insert_one(nuevo_doc)
        return {"mensaje": "Reseña creada exitosamente", "id": str(res.inserted_id)}
    except DuplicateKeyError:
        raise HTTPException(status_code=400, detail="Ya reseñaste este recorrido previamente")
    except OperationFailure as e:
        raise HTTPException(status_code=400, detail=f"Error de validación MongoDB: {e.details}")


@app.put("/resenas/{resena_id}")
def editar_resena(resena_id: str, datos: dict):
    oid = validar_oid(resena_id)
    resena = resenas_col.find_one({"_id": oid})
    if not resena:
        raise HTTPException(status_code=404, detail="Reseña no encontrada")

    if resena.get("estado") == "eliminada":
        realizada_por = resena.get("eliminacion", {}).get("realizada_por")
        if realizada_por == "conductor":
            raise HTTPException(
                status_code=403,
                detail="No puedes editar una reseña eliminada por el conductor",
            )
        raise HTTPException(status_code=400, detail="No se puede editar una reseña eliminada")

    comentario = str(datos.get("comentario", "")).strip()
    if not comentario:
        raise HTTPException(status_code=400, detail="El comentario no puede estar vacío")

    try:
        resenas_col.update_one(
            {"_id": oid},
            {"$set": {
                "calificacion": int(datos["calificacion"]),
                "comentario": comentario,
                "fecha_modificacion": datetime.now(timezone.utc),
            }},
        )
        return {"mensaje": "Reseña actualizada"}
    except OperationFailure as e:
        raise HTTPException(status_code=400, detail=f"Error de validación MongoDB: {e.details}")


@app.delete("/resenas/{resena_id}/pasajero")
def eliminar_resena_pasajero(resena_id: str):
    oid = validar_oid(resena_id)
    res = resenas_col.update_one(
        {"_id": oid},
        {"$set": {
            "estado": "eliminada",
            "eliminacion": {
                "fecha": datetime.now(timezone.utc),
                "realizada_por": "pasajero",
            },
        }},
    )
    if res.matched_count == 0:
        raise HTTPException(status_code=404, detail="Reseña no encontrada")
    return {"mensaje": "Reseña eliminada del perfil público"}


@app.get("/conductores/{documento_conductor}/resenas")
def consultar_resenas_conductor(
    documento_conductor: int,
    orden: str = Query("fecha", enum=["fecha", "utilidad"]),
    page: int = Query(1, ge=1),
    limit: int = Query(10, ge=1, le=100),
):
    campo_orden = "fecha_creacion" if orden == "fecha" else "utilidad"
    filtro = {
        "documento_conductor": documento_conductor,
        "estado": {"$in": ["publicada", "destacada"]},
    }
    skip = (page - 1) * limit
    total = resenas_col.count_documents(filtro)
    cursor = resenas_col.find(filtro).sort([(campo_orden, DESCENDING), ("_id", 1)]).skip(skip).limit(limit)

    items = []
    for d in cursor:
        doc = serializar_doc(d)
        resp = doc.get("respuesta")
        doc["respuesta_texto"] = resp["texto"] if resp else None
        doc["respuesta_fecha"] = resp["fecha_creacion"] if resp else None
        items.append(doc)

    return {"total": total, "page": page, "limit": limit, "items": items}


@app.post("/resenas/{resena_id}/utilidad")
def marcar_util(resena_id: str):
    oid = validar_oid(resena_id)
    res = resenas_col.update_one({"_id": oid}, {"$inc": {"utilidad": 1}})
    if res.matched_count == 0:
        raise HTTPException(status_code=404, detail="Reseña no encontrada")
    return {"mensaje": "Utilidad incrementada"}


@app.get("/pasajeros/{documento_pasajero}/resenas")
def historial_resenas_pasajero(documento_pasajero: int):
    cursor = resenas_col.find({"documento_pasajero": documento_pasajero}).sort("fecha_creacion", DESCENDING)
    items = []
    for d in cursor:
        doc = serializar_doc(d)
        cond = perfiles_col.find_one({"_id": doc["documento_conductor"]})
        doc["nombre_conductor"] = f"{cond['nombre']} {cond['apellidos']}" if cond else str(doc["documento_conductor"])
        resp = doc.get("respuesta")
        elim = doc.get("eliminacion")
        doc["recibio_respuesta"] = "Sí" if resp else "No"
        doc["respuesta_texto"] = resp["texto"] if resp else None
        doc["eliminada_por"] = elim["realizada_por"] if elim else None
        doc["puede_editar"] = doc["estado"] != "eliminada"
        items.append(doc)
    return {"items": items}


@app.post("/calificaciones")
def calificar_pasajero(datos: dict):
    id_viaje = int(datos["id_viaje"])
    doc_conductor = int(datos["documento_conductor"])
    doc_pasajero = int(datos["documento_pasajero"])
    calificacion = int(datos["calificacion"])
    comentario = str(datos.get("comentario", "")).strip()

    viaje = viajes_col.find_one({
        "_id": id_viaje,
        "documento_conductor": doc_conductor,
        "pasajeros": doc_pasajero,
    })
    if not viaje:
        raise HTTPException(
            status_code=400,
            detail="No existe recorrido completado entre este conductor y pasajero",
        )

    nuevo_doc = {
        "id_viaje": id_viaje,
        "documento_conductor": doc_conductor,
        "documento_pasajero": doc_pasajero,
        "calificacion": calificacion,
        "fecha_creacion": datetime.now(timezone.utc),
    }
    if comentario:
        nuevo_doc["comentario"] = comentario

    try:
        res = calificaciones_col.insert_one(nuevo_doc)
        return {"mensaje": "Calificación registrada", "id": str(res.inserted_id)}
    except DuplicateKeyError:
        raise HTTPException(status_code=400, detail="Este pasajero ya fue calificado en este recorrido")
    except OperationFailure as e:
        raise HTTPException(status_code=400, detail=f"Error de validación MongoDB: {e.details}")


@app.get("/pasajeros/{documento_pasajero}/calificaciones")
def calificaciones_recibidas_pasajero(documento_pasajero: int):
    cursor = calificaciones_col.find({"documento_pasajero": documento_pasajero}).sort("fecha_creacion", DESCENDING)
    items = []
    for d in cursor:
        doc = serializar_doc(d)
        cond = perfiles_col.find_one({"_id": doc["documento_conductor"]})
        doc["nombre_conductor"] = f"{cond['nombre']} {cond['apellidos']}" if cond else str(doc["documento_conductor"])
        items.append(doc)
    return {"items": items}


@app.put("/resenas/{resena_id}/respuesta")
def responder_resena(resena_id: str, datos: dict):
    oid = validar_oid(resena_id)
    resena = resenas_col.find_one({"_id": oid})
    if not resena:
        raise HTTPException(status_code=404, detail="Reseña no encontrada")

    texto = str(datos.get("texto", "")).strip()
    if not texto:
        raise HTTPException(status_code=400, detail="El texto de la respuesta es obligatorio")

    ahora = datetime.now(timezone.utc)
    if "respuesta" in resena and resena["respuesta"]:
        update_op = {"$set": {"respuesta.texto": texto, "respuesta.fecha_modificacion": ahora}}
    else:
        update_op = {"$set": {"respuesta": {"texto": texto, "fecha_creacion": ahora}}}

    try:
        resenas_col.update_one({"_id": oid}, update_op)
        return {"mensaje": "Respuesta oficial guardada"}
    except OperationFailure as e:
        raise HTTPException(status_code=400, detail=f"Error de validación MongoDB: {e.details}")


@app.delete("/resenas/{resena_id}/conductor")
def eliminar_resena_conductor(resena_id: str):
    oid = validar_oid(resena_id)
    res = resenas_col.update_one(
        {"_id": oid},
        {"$set": {
            "estado": "eliminada",
            "eliminacion": {
                "fecha": datetime.now(timezone.utc),
                "realizada_por": "conductor",
            },
        }},
    )
    if res.matched_count == 0:
        raise HTTPException(status_code=404, detail="Reseña no encontrada")
    return {"mensaje": "Reseña eliminada por violación de políticas"}


@app.put("/resenas/{resena_id}/estado")
def cambiar_estado_publico(resena_id: str, estado: str = Query(..., enum=["publicada", "destacada"])):
    oid = validar_oid(resena_id)
    res = resenas_col.update_one(
        {"_id": oid, "estado": {"$in": ["publicada", "destacada"]}},
        {"$set": {"estado": estado}},
    )
    if res.matched_count == 0:
        raise HTTPException(status_code=400, detail="Reseña no encontrada o está eliminada")
    return {"mensaje": f"Estado actualizado a {estado}"}


@app.get("/conductores/{documento_conductor}/historial-resenas")
def historial_resenas_conductor(
    documento_conductor: int,
    orden: str = Query("fecha", enum=["fecha", "calificacion"]),
):
    campo_orden = "fecha_creacion" if orden == "fecha" else "calificacion"
    cursor = resenas_col.find({"documento_conductor": documento_conductor}).sort([(campo_orden, DESCENDING), ("_id", 1)])
    items = []
    for d in cursor:
        doc = serializar_doc(d)
        resp = doc.get("respuesta")
        elim = doc.get("eliminacion")
        doc["respondida"] = "Sí" if resp else "No"
        doc["respuesta_texto"] = resp["texto"] if resp else None
        doc["fecha_eliminacion"] = elim["fecha"] if elim else None
        doc["eliminada_por"] = elim["realizada_por"] if elim else None
        items.append(doc)
    return {"items": items}


@app.get("/analitica/top-conductores")
def rfc1_top_conductores(
    fecha_inicio: str = "2026-09-01",
    fecha_fin: str = "2026-12-01",
    zona: Optional[str] = None,
):
    inicio = parsear_fecha_colombia(fecha_inicio, fin_exclusivo=False)
    fin = parsear_fecha_colombia(fecha_fin, fin_exclusivo=True)
    zona_limpia = zona.strip() if zona and zona.strip() else None

    pipeline = [
        {"$match": {
            "estado": {"$in": ["publicada", "destacada"]},
            "fecha_creacion": {"$gte": inicio, "$lt": fin},
        }},
        {"$group": {
            "_id": "$documento_conductor",
            "promedio": {"$avg": "$calificacion"},
            "total_resenas": {"$sum": 1},
        }},
        {"$lookup": {
            "from": "perfiles", "localField": "_id", "foreignField": "_id", "as": "perfil",
        }},
        {"$unwind": "$perfil"},
        {"$match": {} if zona_limpia is None else {"perfil.conductor.zona_tarifaria_origen": zona_limpia}},
        {"$sort": {"promedio": -1, "total_resenas": -1, "_id": 1}},
        {"$limit": 10},
        {"$lookup": {
            "from": "viajes_completados", "localField": "_id", "foreignField": "documento_conductor", "as": "viajes",
        }},
        {"$project": {
            "_id": 0,
            "documento_conductor": "$_id",
            "nombre": {"$concat": ["$perfil.nombre", " ", "$perfil.apellidos"]},
            "zona": "$perfil.conductor.zona_tarifaria_origen",
            "calificacion_promedio": {"$round": ["$promedio", 2]},
            "total_resenas": 1,
            "viajes_completados": {"$size": {"$filter": {
                "input": "$viajes", "as": "v",
                "cond": {"$and": [
                    {"$gte": ["$$v.fecha_fin", inicio]},
                    {"$lt": ["$$v.fecha_fin", fin]},
                ]},
            }}},
        }},
    ]
    return {"items": list(resenas_col.aggregate(pipeline))}


@app.get("/analitica/conductores/{documento_conductor}/evolucion")
def rfc2_evolucion_conductor(documento_conductor: int, anio: int = 2026):
    inicio = datetime(anio, 1, 1, 0, 0, 0, tzinfo=TZ_BOGOTA)
    fin = datetime(anio + 1, 1, 1, 0, 0, 0, tzinfo=TZ_BOGOTA)

    pipeline = [
        {"$match": {
            "documento_conductor": documento_conductor,
            "estado": {"$in": ["publicada", "destacada"]},
            "fecha_creacion": {"$gte": inicio, "$lt": fin},
        }},
        {"$group": {
            "_id": {
                "anio": {"$year": {"date": "$fecha_creacion", "timezone": "America/Bogota"}},
                "mes": {"$month": {"date": "$fecha_creacion", "timezone": "America/Bogota"}},
            },
            "calificacion_promedio": {"$avg": "$calificacion"},
            "total_resenas": {"$sum": 1},
        }},
        {"$sort": {"_id.anio": 1, "_id.mes": 1}},
        {"$project": {
            "_id": 0,
            "anio": "$_id.anio",
            "mes": "$_id.mes",
            "periodo": {"$concat": [{"$toString": "$_id.anio"}, "-", {"$toString": "$_id.mes"}]},
            "calificacion_promedio": {"$round": ["$calificacion_promedio", 2]},
            "total_resenas": 1,
        }},
    ]
    return {"items": list(resenas_col.aggregate(pipeline))}


@app.get("/analitica/comparativo-conductores")
def rfc3_comparativo_universidad(universidad: str):
    pipeline = [
        {"$match": {"universidad": universidad, "conductor.activo": True}},
        {"$lookup": {
            "from": "resenas", "localField": "_id", "foreignField": "documento_conductor", "as": "resenas",
        }},
        {"$lookup": {
            "from": "perfiles",
            "localField": "conductor.zona_tarifaria_origen",
            "foreignField": "conductor.zona_tarifaria_origen",
            "as": "perfiles_zona",
        }},
        {"$project": {
            "nombre": 1, "apellidos": 1, "universidad": 1,
            "zona": "$conductor.zona_tarifaria_origen",
            "resenas_visibles": {"$filter": {
                "input": "$resenas", "as": "r",
                "cond": {"$in": ["$$r.estado", ["publicada", "destacada"]]},
            }},
            "conductores_zona": {"$filter": {
                "input": "$perfiles_zona", "as": "p",
                "cond": {"$eq": ["$$p.conductor.activo", True]},
            }},
        }},
        {"$lookup": {
            "from": "resenas",
            "localField": "conductores_zona._id",
            "foreignField": "documento_conductor",
            "as": "resenas_zona",
        }},
        {"$project": {
            "nombre": {"$concat": ["$nombre", " ", "$apellidos"]},
            "universidad": 1, "zona": 1,
            "calificacion_promedio": {"$avg": "$resenas_visibles.calificacion"},
            "total_resenas": {"$size": "$resenas_visibles"},
            "total_respondidas": {"$size": {"$filter": {
                "input": "$resenas_visibles", "as": "r",
                "cond": {"$ne": [{"$ifNull": ["$$r.respuesta", None]}, None]},
            }}},
            "resenas_zona_visibles": {"$filter": {
                "input": "$resenas_zona", "as": "r",
                "cond": {"$in": ["$$r.estado", ["publicada", "destacada"]]},
            }},
        }},
        {"$project": {
            "nombre": 1, "universidad": 1, "zona": 1, "calificacion_promedio": 1, "total_resenas": 1,
            "porcentaje_respuestas": {"$cond": [
                {"$gt": ["$total_resenas", 0]},
                {"$multiply": [{"$divide": ["$total_respondidas", "$total_resenas"]}, 100]},
                None,
            ]},
            "promedio_zonal": {"$avg": "$resenas_zona_visibles.calificacion"},
        }},
        {"$sort": {"calificacion_promedio": -1, "_id": 1}},
        {"$project": {
            "_id": 0,
            "documento_conductor": "$_id",
            "nombre": 1,
            "universidad": 1,
            "zona": 1,
            "calificacion_promedio": {"$round": ["$calificacion_promedio", 2]},
            "total_resenas": 1,
            "porcentaje_respuestas": {"$round": ["$porcentaje_respuestas", 2]},
            "promedio_zonal": {"$round": ["$promedio_zonal", 2]},
            "por_debajo_promedio_zonal": {"$cond": [
                {"$and": [
                    {"$ne": ["$calificacion_promedio", None]},
                    {"$ne": ["$promedio_zonal", None]},
                ]},
                {"$lt": ["$calificacion_promedio", "$promedio_zonal"]},
                None,
            ]},
        }},
    ]
    return {"items": list(perfiles_col.aggregate(pipeline))}


@app.get("/analitica/tablero-conductor/{documento_conductor}")
def rfa1_tablero_conductor(
    documento_conductor: int,
    fecha_inicio: str = "2026-09-01",
    fecha_fin: str = "2026-12-01",
):
    inicio = parsear_fecha_colombia(fecha_inicio, fin_exclusivo=False)
    fin = parsear_fecha_colombia(fecha_fin, fin_exclusivo=True)

    pipeline_kpis = [
        {"$match": {"_id": documento_conductor, "conductor": {"$exists": True}}},
        {"$lookup": {
            "from": "resenas", "localField": "_id", "foreignField": "documento_conductor", "as": "resenas",
        }},
        {"$project": {
            "nombre": {"$concat": ["$nombre", " ", "$apellidos"]},
            "resenas": {"$filter": {
                "input": "$resenas", "as": "r",
                "cond": {"$and": [
                    {"$gte": ["$$r.fecha_creacion", inicio]},
                    {"$lt": ["$$r.fecha_creacion", fin]},
                ]},
            }},
        }},
        {"$project": {
            "nombre": 1,
            "total_resenas": {"$size": "$resenas"},
            "visibles": {"$filter": {
                "input": "$resenas", "as": "r",
                "cond": {"$in": ["$$r.estado", ["publicada", "destacada"]]},
            }},
            "total_respondidas": {"$size": {"$filter": {
                "input": "$resenas", "as": "r",
                "cond": {"$ne": [{"$ifNull": ["$$r.respuesta", None]}, None]},
            }}},
            "total_eliminadas": {"$size": {"$filter": {
                "input": "$resenas", "as": "r", "cond": {"$eq": ["$$r.estado", "eliminada"]},
            }}},
        }},
        {"$project": {
            "_id": 0,
            "documento_conductor": "$_id",
            "nombre": 1,
            "calificacion_promedio": {"$round": [{"$avg": "$visibles.calificacion"}, 2]},
            "total_resenas": 1,
            "total_respondidas": 1,
            "total_eliminadas": 1,
            "porcentaje_respuestas": {"$cond": [
                {"$gt": ["$total_resenas", 0]},
                {"$round": [{"$multiply": [{"$divide": ["$total_respondidas", "$total_resenas"]}, 100]}, 2]},
                None,
            ]},
        }},
    ]

    pipeline_evolucion = [
        {"$match": {
            "documento_conductor": documento_conductor,
            "estado": {"$in": ["publicada", "destacada"]},
            "fecha_creacion": {"$gte": inicio, "$lt": fin},
        }},
        {"$group": {
            "_id": {
                "anio": {"$year": {"date": "$fecha_creacion", "timezone": "America/Bogota"}},
                "mes": {"$month": {"date": "$fecha_creacion", "timezone": "America/Bogota"}},
            },
            "calificacion_promedio": {"$avg": "$calificacion"},
            "total_resenas": {"$sum": 1},
        }},
        {"$sort": {"_id.anio": 1, "_id.mes": 1}},
        {"$project": {
            "_id": 0,
            "anio": "$_id.anio",
            "mes": "$_id.mes",
            "periodo": {"$concat": [{"$toString": "$_id.anio"}, "-", {"$toString": "$_id.mes"}]},
            "calificacion_promedio": {"$round": ["$calificacion_promedio", 2]},
            "total_resenas": 1,
        }},
    ]

    kpis_res = list(perfiles_col.aggregate(pipeline_kpis))
    if not kpis_res:
        raise HTTPException(status_code=404, detail="Conductor no encontrado")

    return {
        "kpis": kpis_res[0],
        "evolucion": list(resenas_col.aggregate(pipeline_evolucion)),
    }


@app.get("/analitica/tablero-pasajero/{documento_pasajero}")
def rfa2_tablero_pasajero(
    documento_pasajero: int,
    fecha_inicio: str = "2026-09-01",
    fecha_fin: str = "2026-12-01",
):
    inicio = parsear_fecha_colombia(fecha_inicio, fin_exclusivo=False)
    fin = parsear_fecha_colombia(fecha_fin, fin_exclusivo=True)

    pipeline = [
        {"$match": {"_id": documento_pasajero}},
        {"$lookup": {
            "from": "resenas", "localField": "_id", "foreignField": "documento_pasajero", "as": "resenas",
        }},
        {"$lookup": {
            "from": "calificaciones", "localField": "_id", "foreignField": "documento_pasajero", "as": "calificaciones",
        }},
        {"$project": {
            "nombre": {"$concat": ["$nombre", " ", "$apellidos"]},
            "resenas": {"$filter": {
                "input": "$resenas", "as": "r",
                "cond": {"$and": [
                    {"$gte": ["$$r.fecha_creacion", inicio]},
                    {"$lt": ["$$r.fecha_creacion", fin]},
                ]},
            }},
            "calificaciones": {"$filter": {
                "input": "$calificaciones", "as": "c",
                "cond": {"$and": [
                    {"$gte": ["$$c.fecha_creacion", inicio]},
                    {"$lt": ["$$c.fecha_creacion", fin]},
                ]},
            }},
        }},
        {"$project": {
            "_id": 0,
            "documento_pasajero": "$_id",
            "nombre": 1,
            "total_resenas_escritas": {"$size": "$resenas"},
            "promedio_otorgado": {"$round": [{"$avg": "$resenas.calificacion"}, 2]},
            "resenas_con_respuesta": {"$size": {"$filter": {
                "input": "$resenas", "as": "r",
                "cond": {"$ne": [{"$ifNull": ["$$r.respuesta", None]}, None]},
            }}},
            "promedio_recibido": {"$round": [{"$avg": "$calificaciones.calificacion"}, 2]},
        }},
    ]

    res = list(perfiles_col.aggregate(pipeline))
    if not res:
        raise HTTPException(status_code=404, detail="Pasajero no encontrado")
    return res[0]


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", 8000)))
