# Fuentes oficiales y normativa

> [!IMPORTANT]
> **Proyecto de demostración con fines educativos. No está en producción.**
> Las referencias que siguen documentan el origen de los datos del ejemplo
> académico; no constituyen respaldo normativo para decisiones agronómicas
> reales.

Todo el contenido normativo de este repositorio proviene de fuentes oficiales
chilenas. No hay datos inventados ni aproximados.

## Registro de plaguicidas (SAG)

- Dataset: [Listado de plaguicidas](https://datos.gob.cl/dataset/listado-de-plaguicidas)
  (datos.gob.cl, CKAN, resource `c0fb0c34-59a0-476f-bd19-afdd75197ad5`)
- `Listado de Plaguicidas Autorizados` — resource id `4d59dbd7-79dc-42ad-87f9-d53205c773b0`
- `Listado de Plaguicidas Cancelados` — resource id `8d502072-71d1-4a8b-a4ab-110e5887662d`
- `Listado de Plaguicidas Prohibidos` — PDF
  (`e77cfb8f-d6d8-47e7-a99c-bd9c1a094034`), segun Res. N 6.149 de 2023
- `Listado de Plaguicidas Restringidos` — PDF
  (`01375316-775d-405a-bdb6-e7a70d35ea01`), codigo F-RIS-RAI-PA-012,
  ultima actualizacion 24-02-2020

Acceso: `https://datos.gob.cl/api/3/action/datastore_search?resource_id=<id>&limit=5000`

Los snapshots en `data/` se regeneran con `python scripts/refresh_data.py`.

## Limites Maximos de Residuos

- **Norma Tecnica N 209/2020** del MINSAL (Resolucion 892 Exenta, 22-10-2020),
  modificada por el **Decreto N 47 Exento de 2024**.
- Secuencia de aplicacion del art. 6: **Codex Alimentarius → Union Europea →
  Estados Unidos → limite por defecto 0,01 mg/kg**.
- Art. 4: sin autorizacion SAG para la combinacion plaguicida/alimento, el limite
  aplicable es el limite de deteccion (LD) o el limite por defecto.

Esta norma no esta publicada como dataset abierto; el repositorio implementa la
secuencia y el limite por defecto, y marca explicitamente como
`POR_DEFECTO` / `LD` todo limite que provenga de la regla general y no de una
entrada nominal. Los LMR nominales por producto/alimento no estan versionados
aqui: deben consultarse en la tabla oficial vigente.

## Datos que NO estan en el repositorio

Los datos de **etiqueta** (rango de dosis por hectarea, periodo de carencia,
intervalos de re-aplicacion) no tienen fuente abierta en este repositorio.
El agente los trata como no verificados y no bloquea por su ausencia: deben
contrastarse contra la etiqueta fisica del producto.

Tampoco estan versionados los **LMR nominales** por combinacion
plaguicida/alimento de la NT 209, porque la norma no se publica como dataset
abierto. El agente implementa la *secuencia* del art. 6 y marca el resultado
como `POR_DEFECTO` o `LD` cuando aplica la regla general, de modo que nunca
se confunda un valor nominal con la regla general.

## Alcance

Este repositorio es un **ejemplo academico con fines educativos**, construido
para demostrar un patron de arquitectura de agentes LLM (el modelo propone,
el codigo decide). **No esta en produccion**, no tiene soporte ni garantia de
disponibilidad, y no constituye una recomendacion fitoquimica ni sustituye el
juicio profesional ni la consulta de la etiqueta oficial vigente.
