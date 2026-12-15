"""Tests del nucleo deterministico (sin LLM, sin red).

Se ejecutan con la stdlib, sin dependencias externas:

    python -m unittest discover -s tests -v

(Si prefieres pytest: python -m pytest tests/ -q)
"""

from __future__ import annotations

import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agente_fito.planificador import Planificador, parsear_plan  # noqa: E402
from agente_fito.tools.guardrails import (  # noqa: E402
    g_autorizacion_vencida,
    g_carencia_insuficiente,
    g_datos_insuficientes,
    g_dosis_fuera_de_rango,
    g_producto_no_registrado,
    g_residuo_excede_lmr,
    g_sustancia_prohibida,
    g_sustancia_restringida,
)
from agente_fito.tools.lmr import (  # noqa: E402
    LIMITE_POR_DEFECTO_MG_KG,
    cumple_residuo,
    es_combinacion_sin_autorizacion,
    resolver_lmr,
)
from agente_fito.tools.registro_sag import RegistroSAG  # noqa: E402

FECHA = date(2026, 12, 8)


class TestRegistroSAG(unittest.TestCase):
    """El snapshot del registro oficial del SAG."""

    @classmethod
    def setUpClass(cls):
        cls.reg = RegistroSAG.cargar(hoy=FECHA)
        cls.planificador = Planificador(cls.reg)

    def test_registro_carga_registros_reales(self):
        self.assertGreater(len(self.reg.autorizados), 1000)
        self.assertGreater(len(self.reg.cancelados), 200)

    def test_busca_producto_existente(self):
        res = self.planificador.buscar_producto("ACTELLIC AGRO")
        self.assertTrue(res, "ACTELLIC AGRO debe estar en el registro")
        self.assertTrue(res[0]["sustancias_activas"])

    def test_producto_inexistente_no_encuentra(self):
        self.assertEqual(self.planificador.buscar_producto("PRODUCTO QUE NO EXISTE XYZ"), [])

    def test_estado_vencida_detectada(self):
        """PIRIMOR vencio el 2026-10-11 segun el registro."""
        est = self.planificador.estado_producto("PIRIMOR")
        self.assertIsNotNone(est)
        self.assertEqual(est["estado"], "VENCIDA")
        self.assertLess(est["dias_para_vencer"], 0)

    def test_estado_vigente_detectado(self):
        est = self.planificador.estado_producto("ACTELLIC AGRO")
        self.assertIsNotNone(est)
        self.assertIn(est["estado"], {"VIGENTE", "POR_VENCER"})

    def test_producto_cancelado_detectado(self):
        self.assertIsNotNone(self.reg.buscar_cancelado("PATON 50 WP"))

    def test_sustancia_se_resuelve_desde_el_registro(self):
        """El registro manda sobre lo que el modelo escriba."""
        self.assertEqual(
            self.planificador.sustancia_del_registro("ACTELLIC AGRO"), "PIRIMIFÓS-METILO"
        )


class TestSecuenciaLMR(unittest.TestCase):
    """Secuencia de aplicacion del art. 6 de la NT 209/2020."""

    def test_lmr_explicito_tiene_prioridad(self):
        lmr = resolver_lmr(plaguicida="PIRIMIFOS-METILO", alimento="tomate", lmr_explicito=0.5)
        self.assertEqual(lmr.valor_mg_kg, 0.5)
        self.assertEqual(lmr.tipo, "LMR")

    def test_lmr_codex_gana_a_ue_y_usa(self):
        lmr = resolver_lmr(
            plaguicida="X", alimento="Y", codex=0.01, union_europea=0.02, estados_unidos=0.03
        )
        self.assertEqual(lmr.valor_mg_kg, 0.01)
        self.assertIn("Codex", lmr.fuente)

    def test_lmr_ue_gana_a_usa(self):
        lmr = resolver_lmr(
            plaguicida="X", alimento="Y", union_europea=0.02, estados_unidos=0.03
        )
        self.assertEqual(lmr.valor_mg_kg, 0.02)

    def test_lmr_limite_por_defecto(self):
        lmr = resolver_lmr(plaguicida="X", alimento="Y")
        self.assertEqual(lmr.valor_mg_kg, LIMITE_POR_DEFECTO_MG_KG)
        self.assertEqual(lmr.tipo, "POR_DEFECTO")
        self.assertTrue(es_combinacion_sin_autorizacion(lmr))

    def test_rodenticida_queda_en_limite_de_deteccion(self):
        lmr = resolver_lmr(plaguicida="BRODIFACUM", alimento="trigo")
        self.assertEqual(lmr.tipo, "LD")
        self.assertEqual(lmr.valor_mg_kg, LIMITE_POR_DEFECTO_MG_KG)

    def test_cumple_residuo_calcula_porcentaje(self):
        lmr = resolver_lmr(plaguicida="X", alimento="Y", lmr_explicito=0.1)
        r = cumple_residuo(lmr=lmr, residuo_detectado_mg_kg=0.05)
        self.assertTrue(r["cumple"])
        self.assertEqual(r["porcentaje_del_limite"], 50.0)

    def test_cumple_residuo_detecta_exceso(self):
        lmr = resolver_lmr(plaguicida="X", alimento="Y", lmr_explicito=0.1)
        r = cumple_residuo(lmr=lmr, residuo_detectado_mg_kg=0.2)
        self.assertFalse(r["cumple"])
        self.assertFalse(r["marginal"])


class TestGuardrails(unittest.TestCase):
    """Cada guardrail bloquea o deja pasar, segun la regla que codifica."""

    @classmethod
    def setUpClass(cls):
        cls.reg = RegistroSAG.cargar(hoy=FECHA)

    def test_producto_no_registrado_bloquea(self):
        b = g_producto_no_registrado(self.reg, "PRODUCTO INEXISTENTE XYZ")
        self.assertIsNotNone(b)
        self.assertEqual(b.severidad, "BLOQUEO")

    def test_producto_cancelado_bloquea_con_mensaje_especifico(self):
        b = g_producto_no_registrado(self.reg, "PATON 50 WP")
        self.assertIsNotNone(b)
        self.assertIn("CANCELADO", b.codigo)

    def test_autorizacion_vencida_bloquea(self):
        b = g_autorizacion_vencida(
            {"nombre_comercial": "PIRIMOR", "vence": "2026-10-11", "estado": "VENCIDA"}
        )
        self.assertIsNotNone(b)
        self.assertEqual(b.severidad, "BLOQUEO")

    def test_dosis_fuera_de_rango_bloquea(self):
        self.assertIsNotNone(g_dosis_fuera_de_rango(0.5, (1.0, 2.0)))
        self.assertIsNone(g_dosis_fuera_de_rango(1.5, (1.0, 2.0)))

    def test_carencia_insuficiente_bloquea(self):
        b = g_carencia_insuficiente(
            dias_carencia_propuestos=3,
            dias_carencia_etiqueta=14,
            dias_desde_ultima_aplicacion=5,
        )
        self.assertIsNotNone(b)
        # 5 dias desde la ultima aplicacion + 3 de carencia propuesta = 8 < 14
        self.assertEqual(b.datos["dias_hasta_cosecha"], 8)

    def test_carencia_suficiente_no_bloquea(self):
        self.assertIsNone(
            g_carencia_insuficiente(
                dias_carencia_propuestos=14,
                dias_carencia_etiqueta=14,
                dias_desde_ultima_aplicacion=0,
            )
        )

    def test_residuo_sobre_lmr_bloquea(self):
        lmr = resolver_lmr(plaguicida="X", alimento="Y", lmr_explicito=0.01)
        b = g_residuo_excede_lmr(lmr=lmr, residuo_detectado_mg_kg=0.05, mercado="ue")
        self.assertIsNotNone(b)


class TestSustanciasProhibidasYRestringidas(unittest.TestCase):
    """Guardrails sobre el listado oficial de prohibidos y restringidos del SAG."""

    @classmethod
    def setUpClass(cls):
        cls.reg = RegistroSAG.cargar(hoy=FECHA)

    def test_sustancia_prohibida_bloquea(self):
        # DDT esta en el Listado Sistematizado de Plaguicidas Prohibidos.
        b = g_sustancia_prohibida(self.reg, "DDT")
        self.assertIsNotNone(b)
        self.assertEqual(b.codigo, "SAG-004-SUSTANCIA-PROHIBIDA")
        self.assertEqual(b.severidad, "BLOQUEO")

    def test_sustancia_no_prohibida_pasa(self):
        self.assertIsNone(g_sustancia_prohibida(self.reg, "PIRIMIFOS-METILO"))

    def test_guardrail_restringida_responde(self):
        self.assertGreaterEqual(len(self.reg.restringidos), 1)
        g_sustancia_restringida(self.reg, "PARAQUAT")
        self.assertIsNone(g_sustancia_restringida(self.reg, "PIRIMIFOS-METILO"))


class TestGuardrailDatosInsuficientes(unittest.TestCase):
    def test_campo_ausente_bloquea(self):
        b = g_datos_insuficientes({"dosis_kg_ha": None, "mercado": "chile"})
        self.assertIsNotNone(b)
        self.assertEqual(b.codigo, "DAT-001-DATOS-INSUFICIENTES")
        self.assertIn("dosis_kg_ha", b.datos["campos_faltantes"])
        self.assertNotIn("mercado", b.datos["campos_faltantes"])

    def test_todo_presente_no_bloquea(self):
        self.assertIsNone(g_datos_insuficientes({"dosis_kg_ha": 0.5}))


class TestPlanificadorIntegracion(unittest.TestCase):
    """Integracion: un plan entra, sale aprobado o rechazado con su motivo."""

    @classmethod
    def setUpClass(cls):
        cls.planificador = Planificador(RegistroSAG.cargar(hoy=FECHA))

    def test_plan_valido_se_aprueba(self):
        plan = {
            "producto": "ACTELLIC AGRO",
            "cultivo": "tomate",
            "dosis_kg_ha": 0.5,
            "rango_dosis_etiqueta": [0.3, 0.6],
            "dias_carencia_propuestos": 14,
            "dias_carencia_etiqueta": 14,
            "dias_desde_ultima_aplicacion": 0,
            "mercado": "chile",
            "alimento": "tomate",
        }
        res = self.planificador.emitir_plan(plan)
        self.assertEqual(res["estado"], "APROBADO", res.get("bloqueos"))

    def test_plan_con_producto_cancelado_se_rechaza(self):
        plan = {
            "producto": "PATON 50 WP", "cultivo": "tomate",
            "mercado": "chile", "alimento": "tomate",
        }
        res = self.planificador.emitir_plan(plan)
        self.assertEqual(res["estado"], "RECHAZADO")
        self.assertTrue(
            any(b["codigo"] == "SAG-001-PRODUCTO-CANCELADO" for b in res["bloqueos"])
        )

    def test_plan_con_dosis_fuera_de_rango_se_rechaza(self):
        plan = {
            "producto": "ACTELLIC AGRO", "dosis_kg_ha": 99.0,
            "rango_dosis_etiqueta": [0.3, 0.6],
            "mercado": "chile", "alimento": "tomate",
        }
        res = self.planificador.emitir_plan(plan)
        self.assertEqual(res["estado"], "RECHAZADO")
        self.assertTrue(
            any(b["codigo"] == "ETQ-001-DOSIS-FUERA-DE-RANGO" for b in res["bloqueos"])
        )

    def test_plan_con_residuo_excedente_se_rechaza(self):
        plan = {
            "producto": "ACTELLIC AGRO", "mercado": "ue", "alimento": "tomate",
            "residuo_detectado_mg_kg": 5.0, "lmr_codex": 0.01,
        }
        res = self.planificador.emitir_plan(plan)
        self.assertEqual(res["estado"], "RECHAZADO")
        self.assertTrue(
            any(b["codigo"] == "LMR-001-RESIDUO-EXCEDE-LIMITE" for b in res["bloqueos"])
        )

    def test_plan_con_sustancia_prohibida_se_rechaza(self):
        plan = {
            "producto": "METABROMO 1000", "sustancia_activa": "BROMURO DE METILO",
            "mercado": "chile", "alimento": "tomate",
        }
        res = self.planificador.emitir_plan(plan)
        self.assertEqual(res["estado"], "RECHAZADO")
        self.assertTrue(
            any(b["codigo"] == "SAG-004-SUSTANCIA-PROHIBIDA" for b in res["bloqueos"])
        )

    def test_trazabilidad_registra_el_origen_de_cada_dato(self):
        res = self.planificador.validar(
            {"producto": "ACTELLIC AGRO", "mercado": "chile", "alimento": "tomate"}
        )
        texto = " ".join(res.trazabilidad)
        self.assertIn("registro SAG", texto)
        self.assertIn("LMR", texto)


class TestParsingPlan(unittest.TestCase):
    """Parsing del JSON que devuelve el modelo (puede venir envuelto en texto)."""

    def test_parsear_plan_desde_bloque_json(self):
        txt = 'Aqui va el plan:\n```json\n{"producto": "ACTELLIC AGRO", "dosis_kg_ha": 0.5}\n```'
        self.assertEqual(parsear_plan(txt)["producto"], "ACTELLIC AGRO")

    def test_parsear_plan_desde_json_suelto(self):
        self.assertEqual(parsear_plan('{"producto": "X"}')["producto"], "X")

    def test_parsear_plan_rechaza_texto_invalido(self):
        with self.assertRaises(ValueError):
            parsear_plan("no hay json aqui")


if __name__ == "__main__":
    unittest.main(verbosity=2)


class TestCoincidenciaExactaDeNombres(unittest.TestCase):
    """Regresion: un nombre aproximado NO da por registrado un producto.

    Bug encontrado: el guardrail usaba matching fuzzy, por lo que
    'ACTELLIC AGRO 50' (nombre inexistente) pasaba el control y el plan
    quedaba APROBADO con un producto que no existe.
    """

    @classmethod
    def setUpClass(cls):
        cls.reg = RegistroSAG.cargar(hoy=FECHA)

    def test_nombre_inventado_se_bloquea(self):
        b = g_producto_no_registrado(self.reg, "ACTELLIC AGRO 50")
        self.assertIsNotNone(b)
        self.assertEqual(b.codigo, "SAG-002-PRODUCTO-NO-REGISTRADO")

    def test_nombre_existente_pasa(self):
        self.assertIsNone(g_producto_no_registrado(self.reg, "ACTELLIC AGRO"))

    def test_nombre_con_tildes_pasa(self):
        """'ACTELLIC AGRO' con distinta capitalizacion y espacios extra."""
        self.assertIsNone(g_producto_no_registrado(self.reg, "  actellic agro "))

    def test_fragmento_corto_no_genera_falsos_positivos(self):
        """'ZORO' existe; 'ZOR' no. Con nombres <=4 chars el fuzzy es peligroso."""
        self.assertIsNone(g_producto_no_registrado(self.reg, "ZORO"))
        self.assertIsNotNone(g_producto_no_registrado(self.reg, "ZORO X"))

    def test_bloqueo_sugiere_candidatos(self):
        b = g_producto_no_registrado(self.reg, "ACTELLIC AGRO 50")
        self.assertIsNotNone(b)
        self.assertIn("candidatos_similares", b.datos)
        self.assertTrue(b.datos["candidatos_similares"])

    def test_estado_producto_usa_exacta(self):
        from agente_fito.planificador import Planificador

        pl = Planificador(self.reg)
        self.assertIsNotNone(pl.estado_producto("ACTELLIC AGRO"))
        self.assertIsNone(pl.estado_producto("ACTELLIC AGRO 50"))

    def test_sustancia_usa_exacta(self):
        from agente_fito.planificador import Planificador

        pl = Planificador(self.reg)
        self.assertEqual(pl.sustancia_del_registro("ACTELLIC AGRO"), "PIRIMIFÓS-METILO")
        self.assertEqual(pl.sustancia_del_registro("ACTELLIC AGRO 50"), "")


class TestCodigosDeGuardrailUnicos(unittest.TestCase):
    """Regresion: SAG-004 estaba duplicado (por-vencer y sustancia-prohibida)."""

    def test_no_hay_codigos_duplicados(self):
        import inspect
        import re

        from agente_fito.tools import guardrails as G

        codigos: dict[str, list[str]] = {}
        for nombre, fn in inspect.getmembers(G, inspect.isfunction):
            if not nombre.startswith("g_"):
                continue
            for m in re.finditer(r'codigo="([^"]+)"', inspect.getsource(fn)):
                codigos.setdefault(m.group(1), []).append(nombre)

        duplicados = {c: f for c, f in codigos.items() if len(f) > 1}
        self.assertEqual(duplicados, {}, f"codigos duplicados: {duplicados}")


class TestParametrosDelAgente(unittest.TestCase):
    """Regresion: self.max_tokens no existia -> AttributeError en el reintento."""

    def test_agente_expone_los_parametros_de_llamada(self):
        from agente_fito.agente import AgenteFito

        a = AgenteFito()
        for attr in ("max_tokens", "temperatura", "timeout", "max_iteraciones", "modelo", "ruta"):
            self.assertTrue(hasattr(a, attr), f"falta {attr}")


class TestLmrEsquemaDeHerramienta(unittest.TestCase):
    """El schema de la tool debe declarar lmr_explicito (lo usa el codigo)."""

    def test_schema_declara_lmr_explicito(self):
        from agente_fito.agente import AgenteFito

        a = AgenteFito()
        tools = {t["function"]["name"]: t["function"] for t in a._herramientas()}
        props = tools["consultar_lmr"]["parameters"]["properties"]
        self.assertIn("lmr_explicito", props)
