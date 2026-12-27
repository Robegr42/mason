# CORPUS-06 — Normalización y calidad básica

**Estado:** implementado y verificado offline; límites y decisiones abiertas documentados.

**Fuente:** `CORPUS_PIPELINE_SPEC.md` §8–9, §16 y §18, lote 06; `docs/data/document-ir.md`, `docs/data/plaintext.md`.

**Dependencia:** CORPUS-02 a CORPUS-05; reutilizar DocumentIR revisionado, diagnóstico/permiso y recorrido TXT sin alterar snapshots ya publicados.

**Resultado esperado:** transformaciones textuales conservadoras por tipo de bloque y evaluación básica separada de extracción/contenido, con diagnósticos críticos, métricas crudas, abstención y política OCR imposible de activar.

## Objetivo

Mejorar representación técnica de texto cuando exista evidencia, sin reescribir significado ni dar permiso de uso. La normalización produce un derivado con revisión/hash nuevos; los spans y snapshots de revisiones anteriores siguen referidos a sus bytes exactos. La calidad técnica y la aptitud para un corpus objetivo se evalúan por separado.

## Impacto arquitectónico y operaciones de archivos

| Operación | Ruta orientativa | Responsabilidad |
|---|---|---|
| Crear | `mason/data/normalization/` | Reglas por tipo de bloque, NFC de prosa, controles/espacios y reporte de cambios. |
| Crear | `mason/data/quality/` | Métricas Unicode/cobertura, diagnósticos críticos y decisión conservadora con abstención. |
| Actualizar | Servicio/API de `mason.data` del lote 05 | Insertar normalización y calidad entre extracción y selección de vistas, manteniendo linaje de revisión. |
| Crear | `tests/data/test_normalization.py`, `tests/data/test_quality.py`, `docs/data/normalization-quality.md` | Fixtures multilingües, idempotencia, límites y política documentada. |

Evitar otra normalización LF o reparación de mojibake independiente: el extractor TXT ya las realiza con diagnósticos. El nuevo servicio consume esos resultados y no los repite. No incorporar OCR, proveedor LLM, detector lingüístico obligatorio ni filtros avanzados del lote 20.

## Contrato mínimo a fijar antes de codificar

- Perfiles por bloque: prosa puede usar NFC y limpieza demostrable de controles/espacios; `code`, matemáticas, tablas, versos y texto `unknown` usan reglas conservadoras específicas o abstención. No aplicar NFKC global, lowercase, stop words, stemming, traducción, paráfrasis ni corrección ortográfica.
- Cambios: cada regla registra versión, bloque, cantidad y razón sin volcar texto sensible; cambio de texto o estructura crea revisión derivada, mantiene origen/parent_revision_id y recalcula digests. No alterar in situ un snapshot ni resolver un span viejo contra texto nuevo.
- Calidad: distinguir `extraction_quality` (legibilidad/cobertura/Unicode) de `content_quality` (idoneidad para finalidad/perfil). Métricas no aplicables son `null`/None, no cero. Sin gold calibrado, evitar puntuación global que oculte fallos críticos; cualquier score orientativo se etiqueta como no calibrado.
- Decisión: `accept`, `review/quarantine`, `reject` o abstención explícita, con reason codes. Los fallos críticos (texto ilegible, pérdida material, CID no resuelto si aplica, cobertura incierta alta) bloquean aceptación automática; calidad alta no concede permiso de entrenamiento.
- Configuración: rechazar claves `ocr`, `ocr_enabled`, `use_ocr` o adaptadores de reconocimiento equivalentes con `OCR_FORBIDDEN`/`CONFIG_INVALID`; no añadir una ruta de fallback OCR.

## Pasos de ejecución

1. **06.1 — Política y diagnóstico.** Definir perfiles/versiones de reglas y estados de calidad; enlazar diagnósticos de extracción existentes con la nueva evaluación sin borrarlos. Determinar qué bloque se puede normalizar y cuál requiere abstención.
2. **06.2 — Normalización de prosa.** Aplicar NFC y controles/espacios solo con reglas precisas, preservando acentos, scripts no latinos, emoji, ZWJ/ZWNJ y bidi legítimo. Registrar cambios, evitar pérdida de contenido y comprobar idempotencia.
3. **06.3 — Protección estructural.** Para código, fórmulas, tablas, versos y `unknown`, conservar bytes/texto salvo transformación autorizada por tipo; no unir párrafos ni eliminar guiones, cabeceras o notas sin evidencia (PDF y formatos estructurados son posteriores).
4. **06.4 — Revisión derivada.** Integrar transformación con DocumentIR y repositorio/manifiesto del lote 05: crear revisión nueva, parent link, config/rule digest, snapshot y hashes propios. Comprobar que los spans anteriores no se reanclan y que un resultado idéntico no fabrica revisiones arbitrarias.
5. **06.5 — Métricas y cobertura.** Contar U+FFFD, controles/nulos, PUA, scripts/caracteres, cambios y cobertura declarada por bloque/página cuando exista. Separar lo medible de lo desconocido; no inferir cobertura de PDF a partir de número de caracteres ni penalizar CJK, código o matemática con reglas de prosa.
6. **06.6 — Evaluación conservadora.** Aplicar fallos críticos antes de cualquier score; producir razones y abstención. Mantener permisos por finalidad fuera de la calidad: el exportador del lote 05 sigue comprobando autorización y split por separado.
7. **06.7 — Configuración y pruebas.** Rechazar cualquier solicitud OCR, añadir fixtures de prosa NFC, código con escapes/indentación, poesía, ecuación, emoji, RTL/CJK, U+FFFD, controles legítimos/ilegítimos y cobertura parcial. Probar idempotencia, linaje, hashes, nulls, bloqueadores y gates de exportación. Ejecutar solo suite de datos.

## Estrategia de pruebas y aceptación

- Prosa normalizada conserva significado, acentos, alfabetos, emoji y orden; segunda aplicación no cambia texto ni diagnóstico de cambios semánticos.
- Código, fórmulas, versos y tablas no sufren reglas de prosa; controles legítimos o caracteres especiales no se eliminan por una lista genérica.
- U+FFFD asociado a extracción, ilegibilidad, cobertura material incompleta y otros fallos críticos se diagnostican y no se aceptan automáticamente. Lo que no puede medirse se informa como no aplicable, no como calidad cero o perfecta.
- Una revisión normalizada nueva mantiene linaje y no reinterpreta digests, snapshot ni spans anteriores.
- Configuración con OCR activado falla antes de cualquier extractor; pruebas verifican que no se invoca backend visual.
- Ejecutar `unittest` de `tests/data` con Python 3.13 y regresión del flujo TXT/JSONL; no ejecutar la suite completa de Constitution ni descargas.

## Riesgos y decisiones abiertas

- Una puntuación global y thresholds numéricos del spec son ejemplos no calibrados; no tratarlos como estándar hasta contar con corpus etiquetado.
- La “calidad lingüística” necesita adaptador opcional y evaluación posterior; no usarla para rechazar por defecto textos breves, multilingües, poéticos o técnicos.
- La distinción entre literal U+FFFD legítimo y error de extracción puede requerir procedencia del extractor; si falta, abstenerse en vez de afirmar certeza.
- Revisión/retención de derivados deben respetar el backend y la política definidos en CORPUS-05; no crear una segunda fuente de verdad de snapshots.

## Criterio de terminado

Se acepta CORPUS-06 cuando las reglas básicas son conservadoras, versionadas e idempotentes; las métricas y decisiones separan extracción de contenido, los fallos críticos bloquean aceptación automática, la revisión conserva linaje y ninguna configuración habilita OCR.

## Evidencia de ejecución

- Se añadieron `mason/data/normalization/{__init__,report,rules,service}.py` y `mason/data/quality/{__init__,metrics,service}.py`, exportados desde `mason/data/__init__.py` sin cargar modelos, red ni `yaml`.
- La normalización usa el perfil `general_conservative` con reglas versionadas `control-cleanup`, `unicode-nfc`, `collapse-space-runs` y `trim-trailing-whitespace` solo en bloques con tipo explícito de prosa; el bloque genérico `text` del extractor TXT y los tipos protegidos se conservan sin cambios, y documentos parciales se abstienen. Los cambios generan un reporte sin texto, una revisión derivada determinista con `parent_revision_id`, `config_sha256`, `derived_sha256` y snapshot propios; sin cambios no se crea revisión.
- La calidad mide Unicode/controles/PUA/CID, categorías, scripts y cobertura por bloques/páginas observadas con campos no aplicables en `null`; separa `extraction_quality` de `content_quality` (abstención explícita sin gold, `orientative_score: null`, `calibrated: false`) y decide `accept`/`review`/`reject`/`abstain` con códigos. Los fallos críticos bloquean aceptación, incluidos controles eliminados por `control-cleanup` de prosa según el reporte o `NORMALIZATION_APPLIED`, y la calidad no concede permisos.
- El recorrido `mason/data/pipelines/txt.py` integra normalización y calidad entre extracción y selección; conserva el snapshot padre y selecciona el derivado cuando existe (el TXT genérico protegido no genera derivado), mapeando calidad a `rejected`/`not_assigned` con `QUALITY_REJECTED`/`QUALITY_REVIEW_REQUIRED`/`QUALITY_ABSTAINED` y conservando los contratos históricos de manifiestos/reportes. La configuración rechaza claves/valores OCR o de reconocimiento antes de inventariar o extraer (`OCR_FORBIDDEN`).
- Se añadieron `tests/data/test_normalization.py`, `tests/data/test_quality.py` y `docs/data/normalization-quality.md`; se actualizaron `docs/data/pipeline-txt.md` y `AGENTS.md`. Las pruebas cubren que TXT genérico preserva código/versos sin derivado y que prosa tipada se normaliza con linaje e idempotencia.
- Comando ejecutado con Python 3.13 y PyYAML en caché: `PYTHONPATH=/home/robe/.cache/uv/archive-v0/Td1RO9vkBBP23olNbgxd3 /home/robe/.local/share/uv/python/cpython-3.13-linux-x86_64-gnu/bin/python3.13 -m unittest discover -s tests/data -v` — **59 pruebas superadas** (44 preexistentes y 15 nuevas). No se ejecutó la suite constitucional, OCR, red ni descargas; no se hizo commit ni push.
- Límites: el extractor TXT entrega un único bloque `text` sin clasificar prosa/código/versos y permanece protegido sin reglas de prosa; la calidad de contenido permanece en abstención explícita; no hay puntuación calibrada, modelos lingüísticos, perfiles avanzados, reporte de calidad como artefacto separado ni política de retención de snapshots derivados. Detalle en `docs/data/normalization-quality.md`.
