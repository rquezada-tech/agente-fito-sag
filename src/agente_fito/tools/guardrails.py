"""Guardrails: reglas que BLOQUEAN un plan de aplicacion.

Un guardrail no es un aviso: si falla, el plan no se emite. Cada uno explica
por que bloquea y que dato falta para desbloquearlo. Las reglas se evaluan
siempre contra el registro (codigo), nunca contra lo que el modelo afirma.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .lmr import LMR, es_combinacion_sin_autorizacion
from .registro_sag import RegistroSAG


@dataclass(frozen=True)
class Bloqueo:
    """Un guardrail que impide emitir el plan."""

    codigo: str
    severidad: str  # BLOQUEO | ADVERTENCIA
    mensaje: str
    requisito: str  # que se necesita para desbloquear
    datos: dict[str, Any]

    def a_dict(self) -> dict[str, Any]:
        return {
            "codigo": self.codigo,
            "severidad": self.severidad,
            "mensaje": self.mensaje,
            "requisito": self.requisito,
            "datos": self.datos,
        }


def g_producto_no_registrado(registro: RegistroSAG, nombre: str) -> Bloqueo | None:
    """El producto debe existir en el registro de autorizados del SAG.

    La decision usa coincidencia EXACTA (normalizada). Un nombre aproximado
    NO da por registrado un producto: 'ACTELLIC AGRO 50' no existe aunque
    'ACTELLIC AGRO' si. El fuzzy matching solo sirve para SUGERIR candidatos
    cuando el nombre exacto falla.
    """
    if registro.existe_nombre_exacto(nombre):
        return None

    cancelado = registro.buscar_cancelado(nombre)
    if cancelado:
        return Bloqueo(
            codigo="SAG-001-PRODUCTO-CANCELADO",
            severidad="BLOQUEO",
            mensaje=(
                f"'{nombre}' figura en el listado de plaguicidas CANCELADOS por el SAG "
                f"(plazo de comercio y uso: {cancelado.get('PLAZO COMERCIO Y USO', '')[:10]}). "
                f"No puede aplicarse."
            ),
            requisito="Usar un producto vigente en el registro de autorizados.",
            datos={"cancelado": cancelado},
        )

    candidatos = registro.candidatos_aproximados(nombre)
    nombres_candidatos = [
        f.get("NOMBRE COMERCIAL", "") for f in candidatos
    ]
    pista = (
        f" Nombres similares en el registro: {', '.join(nombres_candidatos)}."
        if nombres_candidatos
        else ""
    )
    return Bloqueo(
        codigo="SAG-002-PRODUCTO-NO-REGISTRADO",
        severidad="BLOQUEO",
        mensaje=(
            f"'{nombre}' no fue encontrado en el registro de plaguicidas autorizados "
            f"del SAG (base local: {len(registro.autorizados)} registros)."
            f"{pista}"
        ),
        requisito="Verificar el nombre comercial exacto en la etiqueta o en el registro SAG.",
        datos={
            "nombre_buscado": nombre,
            "candidatos_similares": nombres_candidatos,
        },
    )


def g_autorizacion_vencida(estado: dict[str, Any]) -> Bloqueo | None:
    """La autorizacion SAG del producto debe estar vigente."""
    if estado.get("estado") == "VENCIDA":
        return Bloqueo(
            codigo="SAG-003-AUTORIZACION-VENCIDA",
            severidad="BLOQUEO",
            mensaje=(
                f"La autorizacion SAG de '{estado.get('nombre_comercial')}' vencio el "
                f"{estado.get('vence')}. No puede recomendarse su uso."
            ),
            requisito="Usar un producto con autorizacion vigente al dia de aplicacion.",
            datos=estado,
        )
    return None


def g_por_vencer(estado: dict[str, Any], margen_dias: int = 90) -> Bloqueo | None:
    """Aviso cuando la autorizacion vence dentro del margen configurado."""
    if estado.get("estado") == "POR_VENCER":
        return Bloqueo(
            codigo="SAG-006-AUTORIZACION-POR-VENCER",
            severidad="ADVERTENCIA",
            mensaje=(
                f"La autorizacion de '{estado.get('nombre_comercial')}' vence en "
                f"{estado.get('dias_para_vencer')} dias ({estado.get('vence')}). "
                f"Revisar si la aplicacion podria caer despues de esa fecha."
            ),
            requisito="Confirmar la fecha real de aplicacion.",
            datos=estado,
        )
    return None


def g_dosis_fuera_de_rango(dosis_kg_ha: float, rango: tuple[float, float]) -> Bloqueo | None:
    """La dosis debe estar dentro del rango de la etiqueta."""
    lo, hi = rango
    if lo <= float(dosis_kg_ha) <= hi:
        return None
    return Bloqueo(
        codigo="ETQ-001-DOSIS-FUERA-DE-RANGO",
        severidad="BLOQUEO",
        mensaje=(
            f"La dosis de {dosis_kg_ha} kg/ha esta fuera del rango de etiqueta "
            f"({lo}-{hi} kg/ha)."
        ),
        requisito="Ajustar la dosis al rango indicado en la etiqueta del producto.",
        datos={"dosis": dosis_kg_ha, "rango": list(rango)},
    )


def g_carencia_insuficiente(
    *,
    dias_carencia_propuestos: int,
    dias_carencia_etiqueta: int,
    dias_desde_ultima_aplicacion: int,
) -> Bloqueo | None:
    """El periodo de carencia debe cubrir el intervalo desde la ultima aplicacion."""
    if dias_carencia_etiqueta is None:
        return None
    if dias_desde_ultima_aplicacion + dias_carencia_propuestos < dias_carencia_etiqueta:
        return Bloqueo(
            codigo="ETQ-002-CARENCIA-INSUFICIENTE",
            severidad="BLOQUEO",
            mensaje=(
                f"Con {dias_desde_ultima_aplicacion} dias desde la ultima aplicacion y "
                f"carancia propuesta de {dias_carencia_propuestos} dias, la cosecha "
                f"cabria {dias_desde_ultima_aplicacion + dias_carencia_propuestos} dias "
                f"despues, por debajo de la carencia de etiqueta ({dias_carencia_etiqueta} dias)."
            ),
            requisito=(
                f"Esperar {dias_carencia_etiqueta - dias_desde_ultima_aplicacion} dias mas, "
                f"o mover la fecha de cosecha segun la recomendacion de la etiqueta."
            ),
            datos={
                "dias_desde_ultima_aplicacion": dias_desde_ultima_aplicacion,
                "dias_hasta_cosecha": dias_desde_ultima_aplicacion + dias_carencia_propuestos,
                "carencia_propuesta": dias_carencia_propuestos,
                "carancia_etiqueta": dias_carencia_etiqueta,
            },
        )
    return None


def g_residuo_excede_lmr(
    *, lmr: LMR, residuo_detectado_mg_kg: float, mercado: str
) -> Bloqueo | None:
    """El residuo medido no puede superar el LMR del mercado de destino."""
    if residuo_detectado_mg_kg is None:
        return None
    limite = float(lmr.valor_mg_kg)
    if float(residuo_detectado_mg_kg) <= limite:
        return None
    return Bloqueo(
        codigo="LMR-001-RESIDUO-EXCEDE-LIMITE",
        severidad="BLOQUEO",
        mensaje=(
            f"El residuo de {residuo_detectado_mg_kg} mg/kg supera el LMR de "
            f"{limite} mg/kg ({lmr.fuente}) para el mercado {mercado}. "
            f"No cumple la norma y el lote seria rechazado."
        ),
        requisito="Ajustar el plan o retirar el lote del mercado de destino.",
        datos={"lmr": lmr.a_dict(), "residuo": residuo_detectado_mg_kg, "mercado": mercado},
    )


def g_sin_autorizacion_para_cultivo(
    *, lmr: LMR, producto_autorizado_para_cultivo: bool
) -> Bloqueo | None:
    """Art. 4 NT 209: sin autorizacion para el cultivo, el LMR es LD/por defecto."""
    if producto_autorizado_para_cultivo:
        return None
    if es_combinacion_sin_autorizacion(lmr):
        return Bloqueo(
            codigo="LMR-002-SIN-AUTORIZACION-PARA-CULTIVO",
            severidad="BLOQUEO",
            mensaje=(
                "La combinacion plaguicida/alimento no tiene autorizacion SAG y el LMR "
                f"resultante es {lmr.tipo} ({lmr.valor_mg_kg} mg/kg). "
                "Un residuo detectable ya seria un incumplimiento."
            ),
            requisito="Usar un producto autorizado para ese cultivo.",
            datos={"lmr": lmr.a_dict()},
        )
    return None


def g_sustancia_prohibida(registro: RegistroSAG, sustancia: str) -> Bloqueo | None:
    """Sustancia activa PROHIBIDA en Chile (SAG Res. 6.149/2023). Bloqueo duro."""
    if not sustancia:
        return None
    fila = registro.buscar_prohibida(sustancia)
    if not fila:
        return None
    return Bloqueo(
        codigo="SAG-004-SUSTANCIA-PROHIBIDA",
        severidad="BLOQUEO",
        mensaje=(
            f"La sustancia activa '{fila.get('sustancia_activa', sustancia)}' esta en el "
            f"Listado Sistematizado de Plaguicidas Prohibidos en Chile "
            f"(Res. N 6.149 de 2023). No puede recomendarse su aplicacion."
        ),
        requisito="No usar sustancias activas prohibidas en Chile.",
        datos={"sustancia": fila.get("sustancia_activa"), "cas": fila.get("cas", "")},
    )


def g_sustancia_restringida(registro: RegistroSAG, sustancia: str) -> Bloqueo | None:
    """Sustancia de uso RESTRINGIDO. Bloquea salvo que el plan declare cumplimiento."""
    if not sustancia:
        return None
    fila = registro.buscar_restringida(sustancia)
    if not fila:
        return None
    return Bloqueo(
        codigo="SAG-005-SUSTANCIA-RESTRINGIDA",
        severidad="BLOQUEO",
        mensaje=(
            f"La sustancia activa '{fila.get('sustancia_activa', sustancia)}' es de uso "
            f"RESTRINGIDO en Chile (Res. {fila.get('resolucion', 's/d')}). "
            f"{fila.get('restriccion', '')}"
        ),
        requisito="Cumplir las restricciones vigentes de la resolucion aplicable.",
        datos={"sustancia": fila.get("sustancia_activa"), "resolucion": fila.get("resolucion", "")},
    )


def g_datos_insuficientes(campos_requeridos: dict[str, Any]) -> Bloqueo | None:
    """Faltan datos que el modelo no debe inventar. Bloquea con la lista exacta.

    Este guardrail existe porque comparar 'campo del plan' contra 'campo del plan'
    permite que un modelo que OMITE un campo se salte el control. La ausencia de
    un dato obligatorio es, en si misma, un motivo de rechazo.
    """
    faltantes = [nombre for nombre, valor in campos_requeridos.items() if valor is None]
    if not faltantes:
        return None
    return Bloqueo(
        codigo="DAT-001-DATOS-INSUFICIENTES",
        severidad="BLOQUEO",
        mensaje=(
            "Faltan datos obligatorios para emitir un plan con respaldo normativo: "
            + ", ".join(sorted(faltantes))
            + ". El agente debe consultarlos con las herramientas antes de proponer."
        ),
        requisito="Consultar el registro y la etiqueta del producto antes de proponer el plan.",
        datos={"campos_faltantes": sorted(faltantes)},
    )


def evaluar(
    *,
    registro: RegistroSAG,
    nombre_producto: str,
    estado_producto: dict[str, Any] | None,
    dosis_kg_ha: float | None,
    rango_dosis: tuple[float, float] | None,
    dias_carencia_propuestos: int | None,
    dias_carencia_etiqueta: int | None,
    dias_desde_ultima_aplicacion: int | None,
    lmr: LMR | None,
    residuo_detectado_mg_kg: float | None,
    mercado: str,
    producto_autorizado_para_cultivo: bool | None = None,
    sustancia_activa: str = "",
    datos_requeridos: dict[str, Any] | None = None,
) -> list[Bloqueo]:
    """Ejecuta todos los guardrails y devuelve los bloqueos/advertencias."""
    bloqueos: list[Bloqueo] = []

    # --- Reglas mas graves primero: si la sustancia esta prohibida, nada mas importa.
    b = g_sustancia_prohibida(registro, sustancia_activa)
    if b:
        bloqueos.append(b)
        return bloqueos

    b = g_sustancia_restringida(registro, sustancia_activa)
    if b:
        bloqueos.append(b)

    b = g_producto_no_registrado(registro, nombre_producto)
    if b:
        bloqueos.append(b)
        return bloqueos  # sin registro no se puede seguir evaluando

    if estado_producto:
        b = g_autorizacion_vencida(estado_producto)
        if b:
            bloqueos.append(b)
        w = g_por_vencer(estado_producto)
        if w:
            bloqueos.append(w)

    if dosis_kg_ha is not None and rango_dosis:
        b = g_dosis_fuera_de_rango(dosis_kg_ha, rango_dosis)
        if b:
            bloqueos.append(b)

    if (
        dias_carencia_propuestos is not None
        and dias_carencia_etiqueta is not None
        and dias_desde_ultima_aplicacion is not None
    ):
        b = g_carencia_insuficiente(
            dias_carencia_propuestos=dias_carencia_propuestos,
            dias_carencia_etiqueta=dias_carencia_etiqueta,
            dias_desde_ultima_aplicacion=dias_desde_ultima_aplicacion,
        )
        if b:
            bloqueos.append(b)

    if lmr and residuo_detectado_mg_kg is not None:
        b = g_residuo_excede_lmr(
            lmr=lmr, residuo_detectado_mg_kg=residuo_detectado_mg_kg, mercado=mercado
        )
        if b:
            bloqueos.append(b)

    if lmr and producto_autorizado_para_cultivo is False:
        b = g_sin_autorizacion_para_cultivo(
            lmr=lmr, producto_autorizado_para_cultivo=False
        )
        if b:
            bloqueos.append(b)

    # --- Al final: datos obligatorios ausentes. Se ACUMULA (no corta) para que
    # el motivo mas grave (producto cancelado, sustancia prohibida) sea el
    # primero que el usuario ve.
    if datos_requeridos:
        b = g_datos_insuficientes(datos_requeridos)
        if b:
            bloqueos.append(b)

    return bloqueos
