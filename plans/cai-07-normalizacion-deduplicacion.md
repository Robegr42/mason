# CAI-07 — Normalización conservadora y deduplicación revisable

**Estado:** implementado con límites; ver `docs/constitution/normalization.md` para el contrato y las pruebas reales.

**Fuente:** `MASON_CONSTITUTIONAL_AI_SPEC.md` §5.1, §7.1 y §17 (CAI-07); resultados y contratos previstos en `plans/cai-06-verificacion-inferencia-valores.md`.

**Dependencia:** CAI-06 implementado con límites; las evaluaciones de evidencia y los candidatos directos/inferidos/de valor ya tienen contratos en el checkout.

**Resultado esperado:** vistas de texto normalizado, grupos de duplicados exactos, propuestas de similitud léxica y opción de semejanza semántica con revisión; todas las identidades, revisiones, fuentes, evidencias, condiciones y excepciones permanecen recuperables.

## Objetivo

Reducir repetición y facilitar la revisión sin borrar candidatos ni decidir equivalencias normativas automáticamente. Un cluster es una propuesta de organización, no una nueva norma ni un sustituto de sus miembros. La igualdad textual y la proximidad vectorial no demuestran equivalencia de ámbito, modalidad o excepción.

## Impacto arquitectónico y contratos

- Mantener `Candidate` y `EvidenceAssessment` originales intactos. Crear una vista derivada `NormalizedCandidateView` que preserve ID/digest de candidato, texto original, forma de búsqueda versionada, tipo, modalidad, ámbito textual, condiciones, excepciones, dudas y origen. El texto almacenado no se normaliza Unicode implícitamente; cualquier `casefold`, espacio o puntuación usados para índice se registran como transformación derivada con versión.
- Definir `DuplicateCluster` inmutable con `cluster_id`, proyecto, método (`exact` o `semantic_suggestion`), versión de algoritmo/configuración, miembros como pares `(candidate_id, candidate_digest)`, todos los `evidence_span_ids` y referencias de fuente/revisión, evaluaciones de CAI-06 disponibles, diferencias retenidas, estado `proposed/review_required` y run. No elegir representante que oculte miembros ni sobrescribir candidatos. La síntesis textual, si se ofrece, es una sugerencia con mapeo de cada oración a miembros/evidencia y requiere revisión.
- Definir `PairMatchSuggestion` separada del grafo de CAI-08: pares con score, método, clasificación sugerida (`equivalent`, `refines`, `overlaps`, `conflicts`, `independent`, `uncertain`), explicación breve y diferencias de modalidad, ámbito, negación, condiciones y excepciones. No escribir `Relation` ni `PrincipleRevision` en este lote.
- La clave de duplicado exacto debe incluir al menos texto normalizado para búsqueda, tipo, modalidad, ámbito, condiciones y excepciones. Dos candidatos textualmente iguales con diferente origen/evidencia pueden compartir cluster, pero ambos quedan como miembros distintos. La negación, cuantificadores, operadores, condiciones y excepciones no se eliminan de la clave ni del reporte.
- Usar índice léxico determinista de biblioteca estándar como baseline offline. Prefiltrar pares por proyecto/tipo/ámbito cuando sea útil y registrar cobertura: pares posibles, examinados y descartados por filtro. No fijar un umbral universal sin fixtures por idioma y dominio. Un puerto opcional de similitud semántica puede incorporarse si existe un adaptador verificado; CAI-04 no expone `embed` hoy, así que no presumirlo ni añadirlo a la dependencia global solo para este lote. Un score alto jamás fusiona automáticamente.
- Persistir vistas, pares y clusters como artefactos versionados append-only consultables por proyecto y run, con CAS y migración SQLite secuencial posterior a CAI-06. Referenciar digests exactos para que una edición o nueva evaluación marque la sugerencia como histórica/pendiente de recálculo. El reporte de entrada/salida se vincula a `RunStore` y conserva hashes de configuración, algoritmo, política y snapshot.

## Operaciones de archivos previstas

| Operación | Ruta orientativa | Responsabilidad |
|---|---|---|
| Crear | `mason/constitution/normalization/models.py` | Vistas, sugerencias de par, clusters y reporte con serialización estricta. |
| Crear | `mason/constitution/normalization/lexical.py` | Transformaciones derivadas versionadas, fingerprint exacto, índice/búsqueda léxica y guardas de negación/ámbito. |
| Crear | `mason/constitution/normalization/service.py` | Orquestación por proyecto/run, clasificación conservadora, linaje, CAS y cobertura de pares. |
| Crear solo si se justifica | `mason/constitution/normalization/similarity.py` | Puerto opcional para proponer pares semánticos; ninguna decisión automática de equivalencia. |
| Actualizar | `mason/constitution/persistence/ports.py`, `sqlite.py`, `migrations/` | Almacenar/consultar artefactos versionados y rechazar referencias obsoletas o de otro proyecto. |
| Crear | `tests/constitution/test_normalization.py` | Duplicados exactos, negativos difíciles, linaje, cobertura, persistencia y CAS. |
| Actualizar al ejecutar | `docs/constitution/normalization.md`, `implementation-status.md`, `AGENTS.md` | Contratos, métricas, límites y evidencia. |

No implementar relaciones tipadas de CAI-08, resolución de conflictos CAI-09, revisión/autorización de CAI-10 ni selección C3AI avanzada de evaluación.

## Pasos de ejecución

1. Congelar fixtures antes de ajustar similitud: duplicados literales con fuentes distintas; paráfrasis equivalentes; «debe» frente a «no debe»; misma regla con excepción distinta; ámbito general frente a dominio disjunto; condición `si` frente a regla incondicional; restricción rara y candidata minoritaria; valor abstracto frente a obligación. Definir resultado esperado y casos `uncertain`.
2. Implementar normalizador derivado con versión, idioma y configuración explícitos. Preservar bytes originales y JSON canónico de `Candidate` 1.0/1.1. Calcular fingerprint exacto con campos semánticos críticos y digest de configuración; verificar que un cambio de negación, modalidad, condición, excepción o ámbito cambia la clave.
3. Agrupar duplicados exactos sin reemplazar ni borrar miembros. En cada cluster conservar todos los IDs/digests de candidatos, sus `OriginKind`, spans, fuentes/revisiones y evaluaciones. Un miembro sin evidencia o con verificación insuficiente conserva esa marca; el cluster no la mejora.
4. Implementar recuperación léxica por índice/tokenización reproducible y clasificación conservadora de pares. La recuperación propone candidatos a comparación; la decisión `equivalent` requiere comprobación bidireccional de modalidad, ámbito, condiciones, excepciones y negación. Diferencias o cobertura incompleta producen `overlaps`/`uncertain`/`review_required`, nunca fusión silenciosa.
5. Si se añade un matcher semántico, usarlo solo para ampliar la lista de pares revisables. Registrar proveedor/modelo/revisión, idioma, umbral calibrado y política de datos. No usar embeddings de un adaptador inexistente ni transmitir contenido fuera de las autorizaciones de CAI-04. Preservar resultados léxicos como baseline comparable.
6. Proponer atomización de reglas compuestas solo como sugerencia con texto original, operador `and/or` cuando esté explícito, condiciones/excepciones compartidas y mapeo exacto a fuentes. Si el operador o alcance es incierto, mantener la regla unida y registrar duda. Una síntesis de cluster conserva todas las diferencias y requiere revisión humana antes de generar una revisión de principio.
7. Persistir artefactos y reporte mediante migración secuencial, CAS y run con digests de candidatos/configuración/política. Al leer un cluster, comparar digests de miembros y marcarlo obsoleto si alguno cambió; no reescribir el registro histórico. Exponer consultas por candidato, fuente, ámbito, modalidad y estado de revisión.
8. Emitir reporte antes/después: candidatos de entrada, duplicados exactos, pares examinados/omitidos, clusters propuestos, casos pendientes, distribución de modalidades/fuentes, condiciones y excepciones retenidas, miembros perdidos (debe ser cero) y posible ahorro de tokens solo con tokenizador/modelo/version registrados. No presentar menor número de clusters como mejora normativa automática.

## Pruebas y aceptación

- Una negación, modalidad, excepción o condición diferente impide cluster exacto y fusión automática, aunque la similitud léxica sea alta. Ámbitos disjuntos no se clasifican como equivalentes por texto parecido.
- Duplicados exactos de fuentes diferentes forman un cluster que conserva ambos candidatos, todos sus spans, revisiones y orígenes; cero identidades desaparecen al exportar, serializar y reabrir SQLite.
- Un valor y una obligación textual parecida no se convierten en el mismo tipo; una restricción rara permanece como miembro individual aunque un score de redundancia la penalice.
- Las paráfrasis reciben sugerencia revisable; un matcher semántico opcional no modifica candidatos, relaciones ni estados de aprobación. La síntesis conserva el mapeo de cada frase y marca cualquier pérdida de excepción/alcance como `review_required`.
- Cambio concurrente de candidato, evaluación o política invalida CAS/digest y deja artefactos anteriores históricos; aislamiento de proyecto, migración idempotente y round-trip canónico funcionan.
- El reporte cuenta pares filtrados y comunica cobertura del matching. En proyectos grandes, el prefiltrado evita O(n²) no acotado sin declarar que los pares no inspeccionados son consistentes.
- Suite `unittest` acumulada con Python 3.13, fixtures sintéticos y baseline léxico offline; importar el núcleo no inicializa modelos ni red.

## Riesgos y decisiones al implementar

- Normalizar puntuación o Unicode puede esconder una negación o un operador. El índice derivado debe versionarse y nunca reemplazar el texto original.
- `Candidate.suggested_scope` es texto libre y CAI-06 puede producir evidencias insuficientes. Comparar ámbitos de forma conservadora; falta de estructura implica `uncertain`, no equivalencia.
- Umbrales de embeddings y rankings de redundancia dependen de idioma/dominio; requieren gold local y revisión. La selección por score promedio puede suprimir restricciones poco frecuentes pero importantes.
- El flujo de decisión humana de CAI-10 aún no existe. CAI-07 registra propuestas y estado pendiente; no simula aprobaciones ni colapsa linaje.

## Criterio de terminado

El baseline offline agrupa duplicados exactos y propone pares léxicos revisables con linaje completo. Los casos de negación, ámbito o excepción distinta permanecen separados; el reporte demuestra que ningún candidato, fuente o restricción se perdió. La deduplicación semántica, si existe, queda siempre como sugerencia pendiente de revisión.

## Evidencia de ejecución

- Implementación: `mason/constitution/normalization/` y migración SQLite física `0003` con artefacto inmutable por run, referencias verificadas y commit CAS.
- Pruebas enfocadas: duplicados de fuentes distintas, negativos por negación/modalidad/ámbito/condición/excepción, valor frente a obligación, candidato raro, cobertura de pares, atomización, obsolescencia, aislamiento, referencias, migración y reapertura.
- Suite acumulada: `PYTHONPATH=. .venv/bin/python3 -W error::ResourceWarning -m unittest discover -s tests -t . -q` → 132 pruebas OK.
- Límites: similitud solo léxica y conservadora; sin matcher semántico, calibración humana, síntesis normativa ni decisión de revisión. `RunStore` y el commit de entidades son operaciones locales separadas, con el caso de recuperación documentado en `docs/constitution/normalization.md`.
