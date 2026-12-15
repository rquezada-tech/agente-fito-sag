# Agente Fito SAG

> [!IMPORTANT]
> **Proyecto de demostración con fines educativos.**
> Este repositorio es un **ejemplo académico** construido para ilustrar un patrón
> de arquitectura de agentes LLM: *el modelo propone, el código decide*. **No está
> en producción** y **no debe usarse para tomar decisiones agronómicas reales.**
> No hay soporte, garantía ni validación normativa. Ver
> [Alcance y límites](#alcance-y-límites).

Agente LLM (MiniMax) que redacta **planes de aplicación de plaguicidas** para
cultivos en Chile y los valida contra las fuentes oficiales, con guardrails que
**bloquean** (no solo advierten) cualquier plan sin respaldo normativo.

---

## Índice

- [Nivel 0 — el problema](#nivel-0--el-problema)
- [Arquitectura](#arquitectura)
- [Cómo funciona: iteración a iteración](#cómo-funciona-iteración-a-iteración)
- [Guardrails](#guardrails)
- [Datos reales](#datos-reales)
- [Instalación y uso](#instalación-y-uso)
- [Tests y evals](#tests-y-evals)
- [Estructura del proyecto](#estructura-del-proyecto)
- [Notas de implementación](#notas-de-implementación)
- [Alcance y límites](#alcance-y-límites)

---

## Nivel 0 — el problema

Un agrónomo o *advising* técnico en Chile responde a diario a la pregunta
**"¿puedo aplicar este producto a este cultivo, en esta dosis, y cuándo puedo
cosechar?"**. Para responderla hoy hay que consultar **cuatro fuentes
dispersas**:

```mermaid
flowchart LR
    A["🌱 Productor pregunta<br/>'¿aplico esto en mi tomate?'"] --> B["1. Registro SAG<br/><i>¿existe? ¿vigente?</i>"]
    A --> C["2. Prohibidos / restringidos<br/><i>¿sustancia permitida?</i>"]
    A --> D["3. NT 209 (MINSAL)<br/><i>¿cuál es el LMR?</i>"]
    A --> E["4. Etiqueta del producto<br/><i>¿dosis? ¿carencia?</i>"]

    B --> F["🧠 Cruzar las 4 fuentes<br/>a mano, en cada consulta"]
    C --> F
    D --> F
    E --> F

    F --> G{"¿Error humano?"}

    G -->|"Producto cancelado aplicado"| H["❌ Incumplimiento normativo"]
    G -->|"Sustancia prohibida"| H
    G -->|"Cosecha antes de carencia"| H
    G -->|"Residuo > LMR"| H

    style H fill:#ffd7d7,stroke:#c0392b,stroke-width:2px
    style F fill:#fff4d6,stroke:#f39c12
```

El costo no es solo el tiempo: **cada error tiene consecuencias directas** — un
lote rechazado en el punto de inspección, un producto registrado que se retira
del mercado, o exposición del consumidor a un residuo fuera de norma.

**Lo que propone este agente:** automatizar el cruce de esas fuentes y dejar
que una persona tome la decisión final sobre un plan que ya viene validado y
con su trazabilidad.

---

## Arquitectura

El principio de diseño central, y la razón por la que el agente es fiable:

> **El modelo propone, el código decide.**
> Ninguna regla normativa depende de que el LLM "se acuerde".

```mermaid
flowchart TB
    subgraph USUARIO["👤 Usuario"]
        U["Consulta en lenguaje natural"]
    end

    subgraph AGENTE["🤖 Agente — MiniMax-M4"]
        direction TB
        LLM["LLM<br/><i>redacta la propuesta</i>"]
        LOOP["Loop de tool use<br/><i>máx. iteraciones + corte anti-bucle</i>"]
        LLM <--> LOOP
    end

    subgraph TOOLS["🔧 Herramientas DETERMINISTAS — sin LLM"]
        direction TB
        T1["consultar_registro_producto"]
        T2["consultar_lmr"]
    end

    subgraph DATOS["📂 Fuentes oficiales"]
        D1["data/plaguicidas_autorizados.json<br/><i>1.430 productos</i>"]
        D2["data/plaguicidas_cancelados.json<br/><i>272 productos</i>"]
        D3["data/plaguicidas_prohibidos_restringidos.json<br/><i>145 + 2 sustancias</i>"]
    end

    subgraph DECISION["⚖️ Decisión — 100% en código"]
        G1["11 guardrails<br/><i>SAG / ETQ / LMR / DAT</i>"]
        G2{"¿Hay BLOQUEO?"}
    end

    subgraph SALIDA["📋 Salida"]
        OK["✅ APROBADO<br/><i>plan + trazabilidad</i>"]
        NO["❌ RECHAZADO<br/><i>motivo + requisito a cumplir</i>"]
        HUM["🧑 Revisión humana<br/><i>decisión final</i>"]
    end

    U --> LLM
    LOOP -->|"tool call"| TOOLS
    T1 --> D1
    T1 --> D2
    T2 --> D3
    TOOLS -->|"resultado al modelo"| LLM
    LLM -->|"plan en JSON"| G1
    G1 --> G2
    G2 -->|"no"| OK
    G2 -->|"sí"| NO
    OK --> HUM
    NO --> HUM

    style LLM fill:#e8f0fe,stroke:#4285f4
    style TOOLS fill:#e6f4ea,stroke:#34a853
    style DECISION fill:#fef7e0,stroke:#fbbc04
    style NO fill:#ffd7d7,stroke:#c0392b,stroke-width:2px
    style OK fill:#d7f0dc,stroke:#27ae60,stroke-width:2px
```

### Las dos capas y por qué están separadas

| Capa | Componente | Responsabilidad | Puede equivocarse |
|---|---|---|---|
| **Propone** | MiniMax-M4 (razonamiento) | Leer la consulta, elegir qué herramienta llamar, redactar el plan en JSON | Sí — y está bien |
| **Decide** | Herramientas + guardrails | Verificar existencia, vigencia, sustancia, LMR, dosis, carencia | No — es código determinista |

Si el modelo inventa un LMR, el guardrail no lo usa: el LMR viene de
`consultar_lmr`. Si el modelo omite la dosis, `DAT-001` bloquea. Si el modelo
propone un producto que no existe, `SAG-002` bloquea.

---

## Cómo funciona: iteración a iteración

Este es el recorrido real de una consulta, con las llamadas que hace el agente:

```mermaid
sequenceDiagram
    autonumber
    actor U as Usuario
    participant A as Agente<br/>(loop)
    participant M as MiniMax-M4
    participant T as Herramientas<br/>(deterministas)
    participant G as Guardrails

    U->>A: "Aplicar ACTELLIC AGRO en tomates<br/>a 0,5 kg/ha, carencia 14 días"

    rect rgb(232, 240, 254)
        Note over A,M: Iteración 1 — el modelo pide datos
        A->>M: consulta + sistema + 2 tools disponibles
        M-->>A: tool_call: consultar_registro_producto("ACTELLIC AGRO")
        A->>T: ejecutar (sin LLM)
        T-->>A: encontrado ✓, vigente, PIRIMIFÓS-METILO
        A->>M: resultado de la herramienta
    end

    rect rgb(232, 240, 254)
        Note over A,M: Iteración 2 — el modelo pide el LMR
        M-->>A: tool_call: consultar_lmr("PIRIMIFÓS-METILO", "tomate")
        A->>T: ejecutar (sin LLM)
        T-->>A: 0,01 mg/kg (POR_DEFECTO — art. 6 NT 209)
        A->>M: resultado de la herramienta
    end

    rect rgb(254, 247, 224)
        Note over A,M: Iteración 3 — propuesta
        M-->>A: plan en JSON
    end

    rect rgb(230, 244, 234)
        Note over A,G: Decisión — toda en código
        A->>G: evaluar(plan)
        G->>G: SAG-002 ✓ existe (coincidencia exacta)
        G->>G: SAG-003 ✓ vigente
        G->>G: SAG-004 ✓ no prohibida
        G->>G: DAT-001 ✓ datos completos
        G-->>A: sin bloqueos
    end

    A-->>U: ✅ APROBADO + trazabilidad<br/>(de dónde salió cada dato)
```

### Iteraciones y salidas posibles

```mermaid
flowchart TB
    START(["Consulta del usuario"]) --> I1["Iteración 1<br/><i>el modelo pide datos</i>"]
    I1 --> TOOL["Herramientas deterministas<br/><i>lectura del registro</i>"]
    TOOL --> I2{"¿El modelo ya tiene<br/>lo necesario?"}

    I2 -->|"no"| I3["Iteración 2<br/><i>segunda tool call</i>"]
    I3 --> TOOL
    I2 -->|"sí"| JSON["Plan en JSON"]

    JSON --> PARSE{"¿El JSON parsea?"}
    PARSE -->|"no"| RETRY["Reintento acotado<br/><i>1 sola vez, sin<br/>volver a llamar tools</i>"]
    RETRY --> PARSE
    PARSE -->|"sí"| GR["11 guardrails"]

    GR --> B{"¿Bloqueo?"}
    B -->|"no"| APROB["✅ APROBADO<br/><i>plan + trazabilidad</i>"]
    B -->|"sí"| RECH["❌ RECHAZADO<br/><i>código + mensaje<br/>+ requisito a cumplir</i>"]

    I3 -.->|"misma tool,<br/>mismos args"| CUT["✂️ Corte anti-bucle"]
    I1 -.->|"max_iteraciones<br/>alcanzado"| CUT
    CUT --> RECH

    RETRY -.->|"2º fallo"| ERR["⚠️ ERROR_FORMATO"]

    style APROB fill:#d7f0dc,stroke:#27ae60,stroke-width:2px
    style RECH fill:#ffd7d7,stroke:#c0392b,stroke-width:2px
    style ERR fill:#ffe9c7,stroke:#e67e22
    style CUT fill:#ffe9c7,stroke:#e67e22
```

### Los tres modos de fallo que están controlados

```mermaid
flowchart LR
    subgraph F1["🔁 Fallo de API"]
        A1["HTTP 429 / 5xx"] --> A2["Backoff exponencial<br/>3 intentos"]
        A2 --> A3["ErrorMinimax"]
    end

    subgraph F2["📄 Respuesta sin JSON"]
        B1["content vacío o<br/>texto libre"] --> B2["Reintento acotado<br/><i>1 vez</i>"]
        B2 --> B3["ERROR_FORMATO"]
    end

    subgraph F3["🔁 Tool repetida"]
        C1["misma tool +<br/>mismos args"] --> C2["Corte del loop"]
        C2 --> C3["Traza lo registra"]
    end

    style A3 fill:#ffe9c7,stroke:#e67e22
    style B3 fill:#ffe9c7,stroke:#e67e22
    style C3 fill:#ffe9c7,stroke:#e67e22
```

---

## Guardrails

Cada guardrail devuelve un código, una severidad y **el dato que falta para
desbloquear**. Los de severidad `BLOQUEO` impiden emitir el plan.

```mermaid
flowchart TB
    subgraph SAG["Registro SAG"]
        G1["SAG-001<br/><b>PRODUCTO-CANCELADO</b>"]
        G2["SAG-002<br/><b>PRODUCTO-NO-REGISTRADO</b>"]
        G3["SAG-003<br/><b>AUTORIZACION-VENCIDA</b>"]
        G6["SAG-006<br/><b>AUTORIZACION-POR-VENCER</b><br/><i>advertencia</i>"]
        G4["SAG-004<br/><b>SUSTANCIA-PROHIBIDA</b>"]
        G5["SAG-005<br/><b>SUSTANCIA-RESTRINGIDA</b>"]
    end

    subgraph ETQ["Etiqueta"]
        G7["ETQ-001<br/><b>DOSIS-FUERA-DE-RANGO</b>"]
        G8["ETQ-002<br/><b>CARENCIA-INSUFICIENTE</b>"]
    end

    subgraph LMR["Residuos"]
        G9["LMR-001<br/><b>RESIDUO-EXCEDE-LIMITE</b>"]
        G10["LMR-002<br/><b>SIN-AUTORIZACION-PARA-CULTIVO</b>"]
    end

    subgraph DAT["Datos"]
        G11["DAT-001<br/><b>DATOS-INSUFICIENTES</b>"]
    end

    IN["Plan propuesto por el modelo"] --> ORD{"Orden de severidad"}
    ORD --> G4
    ORD --> G1
    ORD --> G2
    ORD --> G3
    ORD --> G7
    ORD --> G8
    ORD --> G9
    ORD --> G10
    ORD --> G11
    ORD --> G6

    style G4 fill:#ffd7d7,stroke:#c0392b,stroke-width:2px
    style G1 fill:#ffd7d7,stroke:#c0392b,stroke-width:2px
    style G2 fill:#ffd7d7,stroke:#c0392b,stroke-width:2px
    style G6 fill:#fff4d6,stroke:#f39c12
```

| Código | Severidad | Regla |
|---|---|---|
| `SAG-001-PRODUCTO-CANCELADO` | Bloqueo | El producto está en la lista de cancelados del SAG |
| `SAG-002-PRODUCTO-NO-REGISTRADO` | Bloqueo | El nombre comercial **exacto** no existe en el registro |
| `SAG-003-AUTORIZACION-VENCIDA` | Bloqueo | La autorización del producto venció |
| `SAG-004-SUSTANCIA-PROHIBIDA` | Bloqueo | La sustancia activa está en el listado de prohibidos (145 sustancias) |
| `SAG-005-SUSTANCIA-RESTRINGIDA` | Bloqueo | La sustancia activa es de uso restringido |
| `SAG-006-AUTORIZACION-POR-VENCER` | Advertencia | La autorización vence dentro de 90 días |
| `ETQ-001-DOSIS-FUERA-DE-RANGO` | Bloqueo | La dosis propuesta está fuera del rango de etiqueta |
| `ETQ-002-CARENCIA-INSUFICIENTE` | Bloqueo | La cosecha caería antes del periodo de carencia |
| `LMR-001-RESIDUO-EXCEDE-LIMITE` | Bloqueo | El residuo detectado supera el LMR aplicable |
| `LMR-002-SIN-AUTORIZACION-PARA-CULTIVO` | Bloqueo | Sin autorización para ese cultivo, el LMR es LD o por defecto |
| `DAT-001-DATOS-INSUFICIENTES` | Bloqueo | Faltan datos obligatorios verificables |

### Por qué `SAG-002` exige coincidencia exacta

Un detalle de diseño que parece menor y no lo es. El nombre inventado
`"ACTELLIC AGRO 50"` **debía** ser bloqueado, pero el matching difuso lo
dejaba pasar como si fuera `ACTELLIC AGRO`, y el plan quedaba aprobado con un
producto inexistente.

```mermaid
flowchart LR
    Q["Nombre propuesto"] --> EX{"¿Coincide EXACTO<br/>(normalizado)?"}
    EX -->|"sí"| V["✓ Producto registrado"]
    EX -->|"no"| CAN{"¿Está en cancelados?"}
    CAN -->|"sí"| R1["❌ SAG-001"]
    CAN -->|"no"| SUG["💡 Sugerir candidatos<br/><i>sin darlos por<br/>registrados</i>"]
    SUG --> R2["❌ SAG-002"]

    style V fill:#d7f0dc,stroke:#27ae60
    style R1 fill:#ffd7d7,stroke:#c0392b
    style R2 fill:#ffd7d7,stroke:#c0392b
```

El matching difuso se conserva, pero **solo para sugerir** al usuario qué
nombres se le parecen — nunca para decidir que un producto está registrado.

---

## Datos reales

No hay datos simulados ni de ejemplo: todo proviene de fuentes oficiales
chilenas y está versionado en `data/`.

```mermaid
flowchart LR
    subgraph SAGWEB["🌐 Fuentes oficiales"]
        W1["datos.gob.cl<br/><i>API CKAN</i>"]
        W2["sag.gob.cl<br/><i>PDFs oficiales</i>"]
    end

    subgraph REPO["📦 data/ versionado"]
        F1["plaguicidas_autorizados.json<br/><b>1.430</b> productos"]
        F2["plaguicidas_cancelados.json<br/><b>272</b> productos"]
        F3["plaguicidas_prohibidos_restringidos.json<br/><b>145</b> prohibidas + <b>2</b> restringidas"]
        F4["*.pdf<br/><i>originales del SAG</i>"]
    end

    subgraph NORMA["⚖️ Norma"]
        N1["NT N° 209/2020 MINSAL<br/><i>modificada por<br/>Decreto N° 47 Exento 2024</i>"]
    end

    W1 -->|"datastore_search"| F1
    W1 --> F2
    W2 -->|"pdftotext -layout"| F3
    W2 --> F4
    N1 -->|"art. 6: Codex→UE→USA→0,01"| F3

    style REPO fill:#e6f4ea,stroke:#34a853
    style NORMA fill:#fef7e0,stroke:#fbbc04
```

| Archivo | Contenido | Origen |
|---|---|---|
| `plaguicidas_autorizados.json` | 1.430 productos | SAG via datos.gob.cl (CKAN) |
| `plaguicidas_cancelados.json` | 272 productos | SAG via datos.gob.cl (CKAN) |
| `plaguicidas_prohibidos_restringidos.json` | 145 sustancias prohibidas + 2 restringidas | SAG, PDFs oficiales (`pdftotext -layout`) |
| `plaguicidas_prohibidos.pdf` / `_restringidos.pdf` | originales | SAG (F-RIS-RAI-PA-012, Res. 6.149/2023) |

Ver [`FUENTES.md`](FUENTES.md) para la trazabilidad completa.

### La secuencia del art. 6 NT 209

```mermaid
flowchart LR
    IN["LMR aplicable para<br/>plaguicida + alimento"] --> Q1{"¿Valor explícito<br/>en la NT 209?"}
    Q1 -->|"sí"| V1["✅ Valor nominal"]
    Q1 -->|"no"| Q2{"¿Codex<br/>Alimentarius?"}
    Q2 -->|"sí"| V2["✅ Valor Codex"]
    Q2 -->|"no"| Q3{"¿Reglamento<br/>396/2005 (UE)?"}
    Q3 -->|"sí"| V3["✅ Valor UE"]
    Q3 -->|"no"| Q4{"¿EPA /<br/>EE.UU.?"}
    Q4 -->|"sí"| V4["✅ Valor EE.UU."]
    Q4 -->|"no"| V5["⚠️ Límite por defecto<br/><b>0,01 mg/kg</b>"]

    style V5 fill:#fff4d6,stroke:#f39c12
```

El agente **marca explícitamente** el origen de cada LMR (`LMR`, `LD` o
`POR_DEFECTO`) para que nunca se confunda un valor nominal con la regla
general.

---

## Instalación y uso

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e ".[dev]"
export MINIMAX_API_KEY="..."      # la key va por entorno, nunca en el código
```

Requiere Python 3.11+.

```bash
# Consulta en lenguaje natural (el agente decide qué herramientas usar)
.venv/bin/python -m agente_fito.cli consultar \
  "Quiero aplicar ACTELLIC AGRO en tomates a 0,5 kg/ha, carencia 14 días, mercado Chile"

# Búsqueda directa en el registro
.venv/bin/python -m agente_fito.cli buscar "ACTELLIC"

# Resolver un LMR suelto
.venv/bin/python -m agente_fito.cli lmr "PIRIMIFOS-METILO" "tomate"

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

---

## Tests y evals

```mermaid
flowchart LR
    subgraph REGR["🔁 Regresión — sin LLM, sin red"]
        T1["45 tests unitarios<br/><i>unittest, stdlib</i>"]
        T2["12 evals deterministas<br/><i>guardrails, LMR, registro</i>"]
    end

    subgraph E2E["🤖 End-to-end — requiere API"]
        T3["3 evals con MiniMax-M4<br/><i>comportamiento del agente</i>"]
    end

    CI["🟢 GitHub Actions<br/><i>2 jobs</i>"] --> REGR
    CI --> E2E

    REGR -->|"rápido, siempre"| OK1["Bloquea un cambio<br/>que rompa un guardrail"]
    E2E -->|"más lento, con API"| OK2["Detecta deriva<br/>de comportamiento"]

    style REGR fill:#e6f4ea,stroke:#34a853
    style E2E fill:#e8f0fe,stroke:#4285f4
```

```bash
# Tests unitarios del núcleo determinista
PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -v

# Evals deterministas
.venv/bin/python evals/run_evals.py --deterministicos

# Evals end-to-end con el modelo (requiere MINIMAX_API_KEY)
.venv/bin/python evals/run_evals.py --llm

# Validar que los diagramas Mermaid del README son sintacticamente correctos
python3 scripts/check_mermaid.py
```

| Suite | Resultado |
|---|---|
| Tests unitarios | 45/45 |
| Evals deterministas | 12/12 |
| Evals con LLM (MiniMax-M4) | 3/3 |

Los evals deterministas son los de **regresión**: si un cambio rompe un
guardrail, la suite falla antes de tocar el modelo.

---

## Estructura del proyecto

```mermaid
flowchart TB
    subgraph SRC["src/agente_fito/"]
        direction TB
        AG["agente.py<br/><i>loop de tool use</i>"]
        CL["cliente_minimax.py<br/><i>cliente + retries</i>"]
        PL["planificador.py<br/><i>orquesta registro + LMR + guardrails</i>"]
        subgraph TOOLS["tools/ — deterministas"]
            RS["registro_sag.py<br/><i>snapshot del SAG</i>"]
            LM["lmr.py<br/><i>art. 6 NT 209</i>"]
            GR["guardrails.py<br/><i>las reglas que bloquean</i>"]
        end
        AG --> CL
        AG --> PL
        PL --> TOOLS
    end

    subgraph OTROS["otros directorios"]
        EV["evals/run_evals.py"]
        TE["tests/test_nucleo.py"]
        SC["scripts/refresh_data.py"]
        DA["data/ — snapshots oficiales"]
    end

    AG -.-> EV
    PL -.-> TE
    SC -.-> DA
    DA -.-> TOOLS

    style TOOLS fill:#e6f4ea,stroke:#34a853
    style AG fill:#e8f0fe,stroke:#4285f4
```

```
src/agente_fito/
├── agente.py               # loop de tool use: el modelo elige la herramienta
├── cliente_minimax.py      # cliente MiniMax (tool use + retries)
├── planificador.py         # orquesta: registro + LMR + guardrails
└── tools/
    ├── registro_sag.py      # snapshot del SAG (autorizados/cancelados/prohibidos)
    ├── lmr.py              # secuencia art. 6 NT 209 (Codex → UE → USA → default)
    └── guardrails.py       # las reglas que bloquean
evals/run_evals.py          # harness de evals
tests/test_nucleo.py        # tests del núcleo determinista
scripts/refresh_data.py     # regenera los snapshots desde las fuentes oficiales
data/                       # snapshots de datos oficiales (versionados)
```

---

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
- **La sustancia activa se resuelve desde el registro**, no desde lo que el
  modelo escribió: si el modelo la omite o la inventa, manda el SAG.
- **Los datos de etiqueta no tienen fuente abierta** (rango de dosis, periodo
  de carencia). El agente no los exige: los declara como no verificados en vez
  de bloquear el plan por un dato que no puede comprobar.
- `data/` se versiona para que los evals sean reproducibles. Para refrescar
  los datos: `python scripts/refresh_data.py`.

---

## Alcance y límites

> [!WARNING]
> **Esto es un ejemplo académico. No está en producción.**

- **No es una herramienta agronómica.** No reemplaza el juicio de un
  profesional fitoquímico, la consulta de la etiqueta oficial vigente ni la
  revisión de un agrónomo o asesor SAG.
- **No hay soporte, SLA, ni garantía de disponibilidad.** Es un repositorio
  de demostración técnica con fines educativos.
- **Los datos son un snapshot.** El registro del SAG se actualiza
  periódicamente; este repositorio congela una fecha de descarga. Los LMR
  nominales por producto/alimento **no** están versionados (la NT 209 no se
  publica como dataset abierto): el agente resuelve la secuencia del art. 6 y
  marca el resultado como `POR_DEFECTO` o `LD` cuando aplica la regla general.
- **Los datos de etiqueta no están.** Dosis por hectárea, periodo de carencia
  e intervalos de re-aplicación deben contrastarse contra la etiqueta física
  del producto.
- **La revisión humana es obligatoria.** Un plan `APROBADO` significa "no se
  detectó un incumplimiento en los datos disponibles", no "es seguro aplicar".

### Cómo tendría que llevarse a producción

Este demo no incluye lo siguiente, y serían requisitos reales:

1. **API oficial del SAG** en lugar de snapshots descargados, con control de
   concurrencia para no responder con datos vencidos.
2. **Fuente de etiquetas**: scraping o acuerdo con titulares para dosis y
   carencia, con revisión humana de la extracción.
3. **Tabla de LMR nominal** de la NT 209 vigente, versionada con su fecha.
4. **Trazabilidad completa** de cada dato: qué consulta, cuándo, y con qué
   versión del dataset.
5. **Auditoría**: registro inmutable de cada consulta y veredicto.
6. **Revisión humana obligatoria** antes de que un plan llegue a un productor.

---

## Licencia

MIT — ver [`LICENSE`](LICENSE).

---

**MSc. Rodrigo Quezada Lastra**
