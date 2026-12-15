# Agente Fito SAG

Agente LLM (MiniMax) que redacta **planes de aplicación de plaguicidas** para
cultivos en Chile y los valida contra las fuentes oficiales, con guardrails que
**bloquean** (no solo advierten) cualquier plan sin respaldo normativo.

Problema real que resuelve: un agrónomo o un advising técnico en Chile necesita
responder "¿puedo aplicar este producto a este cultivo, en esta dosis, y
cuándo puedo cosechar?" hoy contra tres fuentes que están dispersas: el
registro de plaguicidas del SAG, el listado de sustancias prohibidas y
restringidas, y la Norma Técnica N° 209/2020 del MINSAL (LMR). Consultar las
tres y cruzarlas a mano es lento y propenso a errores — y un error tiene
consecuencias directas: un producto cancelado aplicado, una sustancia
prohibida, o una cosecha antes del periodo de carencia.

## Principio de diseño: el modelo propone, el código decide

El LLM **nunca** decide si un producto está autorizado, cuál es el LMR
aplicable o si la dosis es legal. Para eso están las herramientas, que son
deterministas y leen las fuentes oficiales:

```
usuario → LLM (tool use) → herramientas deterministas → guardrails → veredicto
                  ↑                                    ↓
                  └────────── plan + trazabilidad ──────┘
```

Si el modelo inventa un dato, el guardrail `DAT-001` lo detecta; si omite un
campo, el plan se rechaza por falta de datos. Ninguna regla depende de que el
modelo "se acuerde".

## Fuentes de datos (todas reales, versionadas en `data/`)

| Archivo | Contenido | Origen |
|---|---|---|
| `plaguicidas_autorizados.json` | 1.430 productos | SAG via datos.gob.cl (CKAN) |
| `plaguicidas_cancelados.json` | 272 productos | SAG via datos.gob.cl (CKAN) |
| `plaguicidas_prohibidos_restringidos.json` | 145 sustancias prohibidas + 2 restringidas | SAG, PDFs oficiales (`pdftotext -layout`) |
| `data/plaguicidas_prohibidos.pdf` / `_restringidos.pdf` | originales | SAG (F-RIS-RAI-PA-012, Res. 6.149/2023) |

Normativa citada en el código: **NT N° 209/2020** (MINSAL, Res. 892 Exenta del
22-10-2020, modificada por el **Decreto N° 47 Exento de 2024**), que fija la
secuencia de aplicación del LMR: **Codex → UE → EE.UU. → límite por defecto
(0,01 mg/kg)**.

## Guardrails

Cada guardrail devuelve un código, una severidad y el dato que falta para
desbloquear. Los bloqueos **BLOQUEO** impiden emitir el plan.

| Código | Regla |
|---|---|
| `SAG-001-PRODUCTO-CANCELADO` | El producto está en la lista de cancelados del SAG |
| `SAG-002-PRODUCTO-NO-REGISTRADO` | El producto no existe en el registro |
| `SAG-003-AUTORIZACION-VENCIDA` | La autorización del producto venció |
| `SAG-004-SUSTANCIA-PROHIBIDA` | La sustancia activa está en el listado de prohibidos (145 sustancias) |
| `SAG-005-SUSTANCIA-RESTRINGIDA` | La sustancia activa es de uso restringido |
| `ETQ-001-DOSIS-FUERA-DE-RANGO` | La dosis propuesta está fuera del rango de etiqueta |
| `ETQ-002-CARENCIA-INSUFICIENTE` | La cosecha caería antes del periodo de carencia |
| `LMR-001-RESIDUO-EXCEDE-LIMITE` | El residuo detectado supera el LMR aplicable |
| `LMR-002-SIN-AUTORIZACION-PARA-CULTIVO` | El producto no está autorizado para ese cultivo |
| `DAT-001-DATOS-INSUFICIENTES` | Faltan datos obligatorios verificables |

## Instalación

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e ".[dev]"
export MINIMAX_API_KEY="..."      # la key se pasa por entorno, nunca en el código
```

Requiere Python 3.11+.

## Uso

```bash
# Consulta en lenguaje natural (el agente decide qué herramientas usar)
.venv/bin/python -m agente_fito.cli consultar \
  "Quiero aplicar ACTELLIC AGRO en tomates a 0,5 kg/ha, carencia 14 días, mercado Chile"

# Búsqueda directa en el registro
.venv/bin/python -m agente_fito.cli buscar "ACTELLIC"

# Estado del snapshot de datos
.venv/bin/python -m agente_fito.cli registro
```

Salida típica:

```
ESTADO: APROBADO
PLAN: producto=ACTELLIC AGRO  sustancia_activa=PIRIMIFÓS-METILO
      dosis=0.5 kg/ha  mercado=Chile
LMR: 0.01 mg/kg (POR_DEFECTO - art. 6 NT 209)
TRAZA: 2 consultas a herramientas, 6.050 tokens
```

## Tests y evals

```bash
# Tests unitarios del núcleo determinista (sin LLM, sin red)
PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -v

# Evals deterministas: miden el código (guardrails, LMR, registro)
.venv/bin/python evals/run_evals.py --deterministicos

# Evals end-to-end con el modelo (requiere MINIMAX_API_KEY)
.venv/bin/python evals/run_evals.py --llm
```

Estado actual:

| Suite | Resultado |
|---|---|
| Tests unitarios | 35/35 |
| Evals deterministas | 11/11 |
| Evals con LLM (MiniMax-M4) | 3/3 |

Los evals deterministas son los de **regresión**: si un cambio rompe un
guardrail, el suite falla antes de tocar el modelo.

## Estructura

```
src/agente_fito/
├── agente.py               # loop de tool use: el modelo elige la herramienta
├── cliente_minimax.py      # cliente MiniMax (tool use + retries)
├── planificador.py         # orquesta: registro + LMR + guardrails
└── tools/
    ├── registro_sag.py     # snapshot del SAG (autorizados/cancelados/prohibidos)
    ├── lmr.py              # secuencia art. 6 NT 209 (Codex → UE → USA → default)
    └── guardrails.py       # las reglas que bloquean
evals/run_evals.py          # harness de evals
tests/test_nucleo.py        # tests del núcleo determinista
data/                       # snapshots de datos oficiales (versionados)
```

## Notas de implementación

- **MiniMax-M4 es un modelo de razonamiento**: con prompts largos + tool use,
  el campo `content` puede llegar vacío y la respuesta real queda en
  `reasoning_content`. El cliente lo usa como fallback y el parser del plan
  toma el **último** bloque JSON balanceado (el razonamiento puede incluir
  bloques intermedios).
- **Reintento acotado**: si la respuesta no trae JSON, se repregunta una vez
  por el bloque JSON, sin volver a llamar a las herramientas.
- **Anti-bucle**: si el modelo repite la misma herramienta con los mismos
  argumentos, el loop corta y lo registra en la traza.
- La sustancia activa se resuelve **desde el registro**, no desde lo que el
  modelo escribió: si el modelo la omite o la inventa, manda el SAG.
- `data/` se versiona para que los evals sean reproducibles. Para refrescar
  los datos, ver `scripts/refresh_data.py`.

## Alcance

Es una demostración técnica. No reemplaza el juicio de un profesional
fitoquímico ni la consulta de la etiqueta oficial del producto: los datos de
etiqueta (rango de dosis, periodo de carencia) no tienen fuente abierta en
este repositorio y deben verificarse contra el registro físico del producto.

---

Rodrigo Quezada Lastra
