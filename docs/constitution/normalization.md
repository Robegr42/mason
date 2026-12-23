# Normalización conservadora y deduplicación CAI-07

`mason.constitution.normalization` organiza los candidatos de un proyecto para revisión sin cambiar `Candidate`, `EvidenceAssessment`, `Relation`, `PrincipleRevision` ni estados de aprobación. El baseline es local y determinista; no carga embeddings, modelos ni proveedores.

## Entrada y salida

`normalize_project(store=..., project_id=..., run_id=..., language="es")` toma un snapshot de los candidatos actuales, sus spans/fuentes/revisiones y evaluaciones de evidencia vigentes. Crea un run `candidate-normalization`, persiste un `NormalizationRun` inmutable por CAS y termina con una referencia de salida cuyo digest coincide con el artefacto. `load_normalization_result` solo entrega el artefacto si el run está `completed` y los tres digests y la referencia de salida coinciden. `normalization_is_current` detecta cambios de candidato, fuente/revisión, evaluación o política; el registro histórico permanece legible.

El artefacto es JSON canónico `schema_version="1.0"` y contiene:

- `CandidateView`: digest de la versión exacta del candidato, enunciado original, forma para búsqueda, versión de algoritmo, idioma, tipo, modalidad, ámbito, condiciones, excepciones, dudas, estado, origen, referencias de spans/fuentes/revisiones con digests y evaluaciones de CAI-06. La vista no sustituye el candidato original.
- `DuplicateCluster`: huella, todos los IDs y digests miembros, unión verificable de fuentes y evaluaciones, `review_required`. Un cluster exacto agrupa texto/atributos iguales de fuentes distintas sin borrar ninguna identidad.
- `PairSuggestion`: score léxico en puntos básicos (0–10 000), razones de diferencia y clasificación propuesta `overlaps` o `uncertain`, siempre `review_required`. La similitud léxica nunca produce `equivalent` ni una relación del grafo.
- `AtomizationSuggestion`: propuesta revisable cuando el enunciado contiene una sola conjunción o disyunción textual; conserva la regla original, operador, partes y condiciones/excepciones compartidas. No crea dos normas nuevas.
- Reporte derivado: candidatos de entrada/retenidos, miembros perdidos (invariante cero), pares posibles/examinados/filtrados, clusters, sugerencias, modalidades y fuentes, condiciones/excepciones conservadas. `token_savings=None` porque no hay tokenizador/modelo versionado para estimarlo.

## Algoritmo y límites

`normalize_search` aplica `casefold` y compacta espacios solo para la vista derivada; conserva puntuación y operadores. `exact_fingerprint` incluye versión, idioma, texto de búsqueda, tipo, modalidad, ámbito, condiciones y excepciones. No cambia el Unicode ni el JSON almacenado en `Candidate`. La huella no incluye la procedencia: candidatos textualmente idénticos de fuentes distintas se agrupan, manteniendo ambos orígenes en el cluster.

`propose_pairs` recupera pares del mismo proyecto/tipo que comparten términos, con límite de tamaño por posting. El servicio acota el lote a 500 candidatos por defecto y registra el número total de pares posibles frente a los examinados. Los pares filtrados quedan sin examinar; el reporte no los declara independientes ni consistentes. Un cambio de negación, modalidad, ámbito, condición, excepción u origen genera una razón visible y una clasificación `uncertain`. La semejanza léxica alta con los atributos iguales solo sugiere `overlaps`, sin equivalencia normativa. Un valor y una obligación de tipos diferentes no se fusionan.

Las fuentes con idioma explícito de base diferente del idioma del run bloquean el análisis. Los candidatos sin spans se conservan como vistas sin fuentes; no adquieren evidencia por estar en un cluster. Las evaluaciones ausentes o insuficientes permanecen visibles. No hay matcher semántico/embeddings, síntesis de reglas ni revisión/autorización humana implementada; esas rutas requieren contratos y gold propios. La atomización es una ayuda textual conservadora que siempre exige revisión.

## Persistencia

La migración SQLite física `0003` añade `normalization_runs` con índice por proyecto/secuencia. La tabla almacena el artefacto completo como una entidad append-only, lo que permite confirmar vistas, pares, clusters, atomizaciones y reporte en una sola transacción CAS. `EntityBatch.normalization_runs` valida referencias a candidatos, spans, fuentes, revisiones, evaluaciones y al run activo, incluidos sus digests. Las consultas permiten filtrar por candidato, fuente, ámbito, modalidad y presencia de propuestas pendientes. La migración v2→v3 conserva proyectos, eventos y el digest de estado cuando la tabla nueva está vacía.

La actualización del `RunStore` y el commit de entidades son operaciones locales separadas. Una caída entre ambas puede dejar un artefacto confirmado y un run sin salida final; `load_normalization_result` no lo presenta como resultado completado. El llamador debe reconciliar ese caso antes de repetir con un nuevo `run_id`. Una propuesta obsoleta se detecta al consultar, sin reescribir el artefacto histórico.

## Verificación

Las pruebas offline cubren duplicados exactos de fuentes distintas y conservación de evaluaciones, negación/modalidad/ámbito/condiciones/excepciones distintas, valor frente a obligación, candidato raro, cobertura de pares, atomización revisable, round-trip canónico, aislamiento de proyecto, CAS obsoleto, migración v1/v2→v3 y reapertura. El baseline léxico no mide equivalencia semántica real ni autoriza fusiones.
