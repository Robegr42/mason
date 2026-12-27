# CAI-20 — Comparación de releases, regresión y diagnóstico de fallos

**Estado:** implementado con límites explícitos; gate conjunto, protocolo pareado, comparación de releases y ablaciones, métricas, preferencias humanas separadas, revisión de atribuciones y seguimiento local. Tras la revisión de integridad, la suite offline pasó 380 pruebas con Python 3.13 y `ResourceWarning` como error. El diseño `controlled` exige revisiones, fuentes y campos sustantivos de casos y rúbricas exactos; las ablaciones solo omiten reglas aisladas sin excepciones ni restricciones duras. Consultar `docs/constitution/comparisons.md`.

**Fuente:** `MASON_CONSTITUTIONAL_AI_SPEC.md` §5.1 (`FailureAttribution`), §11.5–11.8, §13.2 y §17 (CAI-20). **Dependencia:** CAI-19 implementado con límites; CAI-21 consumirá únicamente resultados y decisiones autorizados de este lote.

## Objetivo y punto de partida

Comparar releases y variantes experimentales mediante casos pareados, detectar regresiones por caso/principio y registrar hipótesis de fallo revisables. La comparación no ratifica, enmienda ni reemplaza una release. Debe distinguir adherencia del modelo, preferencia humana, utilidad, rechazo injustificado, fallos críticos, incertidumbre y coste.

Hoy `InferenceConfig` y `EvalRun` describen una release, `ExperimentProtocol` 1.0 vincula un dataset a una release y `run_inference_evaluation` ejecuta `baseline/full/retrieved` para ese vínculo. `open_test_once` consume la exposición confirmatoria y CAI-19 la vincula atómicamente a un run. `SQLiteStore` conserva los artefactos con la migración física `0015`; `RunStore` registra la ejecución. No existe un tracker general de Mason en el checkout: las menciones del README son visión futura, no una API disponible. La suite de CAI-19 usa fixtures sintéticos y no demuestra diferencias de calidad entre modelos reales.

## Impacto arquitectónico y contratos

- Añadir un `ComparisonProtocol` inmutable y versionado, separado de `ExperimentProtocol` 1.0 para no romper su lectura estricta. Congela hipótesis y métrica primaria, diseño `controlled` o `end_to_end`, releases/digests, dataset y cohortes, mapeo de casos/rúbricas entre releases, modelo y juez, prompts, seeds, settings, límites, política de empates/ausentes y umbral de regresión **antes** de test. Desviaciones posteriores producen resultado exploratorio; no cambian el protocolo congelado.
- Para `controlled`, exigir mismos casos y familias, rúbrica común revisada aplicable a ambas releases, modelo/juez y revisiones, seeds, parámetros y presupuesto comparable; registrar cualquier diferencia de longitud/contexto. El vínculo actual caso→release no autoriza equivalencia semántica: un `CaseAlignment` revisado debe justificarla. Si fuentes, candidatos, rúbricas o casos no son comparables, clasificar `end_to_end` o bloquear la etiqueta controlada. Reportar la matriz de diferencias, no inferir causalidad de una comparación extremo a extremo.
- Evaluar ambas releases sobre **una sola exposición** de test para el protocolo pareado. Extender el gate de CAI-17 y el vínculo de CAI-19 con un manifiesto conjunto, una transacción para apertura/vínculos y un único conjunto congelado de casos. No llamar dos veces al runner de test de una release ni volver a abrir un test ya expuesto. La comparación retrospectiva de runs existentes es de solo lectura; solo es pareada si los digests del conjunto, casos, rúbricas y condiciones coinciden. Una interrupción sin resultado conserva la exposición consumida y exige test independiente para otra confirmación.
- Representar cada ablación como `AblationSpec` experimental derivada de un digest de release: revisión omitida o reformulada, motivo, cierre de dependencias/condiciones/excepciones, aprobación para evaluar y hash del prompt efectivo. No escribir una nueva release ni cambiar sus revisiones. Rechazar una vista incoherente o que pierda silenciosamente una restricción dura; marcar cualquier contrafactual que no pueda publicarse como tal.
- Persistir `ComparisonRun` y un reporte pareado inmutables con referencias y digests de `EvalRun`, respuestas y juicios exactos. Medir por caso, principio, familia y brazo: adherencia con denominadores e inciertos, violaciones críticas, utilidad/rechazo excesivo, preferencias humanas independientes y uso/coste. Calcular deltas y regresiones con N y límites estadísticos explícitos; nunca ocultar un fallo crítico tras un promedio ni contar una respuesta ausente como éxito. No rellenar preferencia humana con salida del juez.
- Crear `FailureAttribution` append-only con categoría candidata (`source_evidence`, `specification`, `applicability`, `judge`, `dataset_label`, `model_capability`, `tool_or_environment`, `unknown`), caso/run/versiones exactas, observación, evidencia verificable, incertidumbre, actor y acción propuesta. Permitir hipótesis múltiples y revisión CAI-10; la revisión conserva el historial y enlaza la comprobación/regresión posterior. Ninguna categoría adjudica culpa causal ni habilita enmiendas normativas automáticamente. El texto de test permanece protegido y no se vuelve insumo de CAI-21.
- Usar `RunStore` y SQLite como fuente de verdad para seguimiento **local**: consultas por proyecto, protocolo, release, caso, estado y digest, más una proyección/exportación local de métricas y manifiestos. No crear un segundo tracker. Si aparece una API nativa de tracking, definir un adaptador de lectura/publicación idempotente sin hacerla dependencia obligatoria de este lote.

## Operaciones de archivos previstas

| Operación | Ruta orientativa | Responsabilidad |
|---|---|---|
| Crear | `mason/constitution/evaluation/{comparison,ablation,regression,failures,tracking}.py` | Protocolo pareado, alineación, métricas, regresión y diagnóstico revisable. |
| Actualizar | `mason/constitution/evaluation/protocol.py`, `mason/constitution/inference/{experiment,models,compiler}.py` | Una exposición conjunta; vistas experimentales y refs exactas sin alterar releases. |
| Actualizar | `mason/constitution/governance/{models,store,review}.py` | Acción y cola de revisión de atribuciones; vigencia, separación de autores y autorización. |
| Crear/actualizar | `mason/constitution/persistence/migrations/m0016_comparisons.py`, `migrations/__init__.py`, `sqlite.py`, puertos de persistencia | Append-only, índices, CAS, aislamiento, migración idempotente y digest de estado. Confirmar número físico libre antes de escribir. |
| Crear | `tests/constitution/test_{comparison,ablation,regression,failure_tracking}.py` | Fixtures pareados y negativos de test, permisos y consistencia. |
| Crear/actualizar al ejecutar | `docs/constitution/comparisons.md`, `implementation-status.md`, `persistence.md`, `AGENTS.md` y este plan | Contratos, diseño real, pruebas y límites. |

## Pasos de ejecución

1. Congelar un fixture con dos releases ratificadas, caso compartido con rúbrica revisada para ambas, preferencia humana independiente, solicitud legítima y una violación crítica inducida. Definir antes de mirar el test la métrica principal y el umbral de regresión. Probar primero comparación de runs `dev` persistidos sin nueva inferencia.
2. Implementar protocolo/alineación estrictos y reporte pareado puro. Rechazar diferencias de caso, rúbrica, modelo, juez, seed o presupuesto que invaliden `controlled`; registrar explícitamente los cambios permitidos en `end_to_end`. Añadir pruebas con denominadores cero, inciertos, datos faltantes y muestra pequeña.
3. Implementar ablaciones como vistas experimentales locales, con cierre de relaciones y prompt digest. Comprobar que la release de origen y su snapshot son byte a byte idénticos antes/después; una ablación que elimina una excepción obligatoria debe fallar.
4. Integrar la única apertura de test con protocolo conjunto y runs hijos. Validar CAS, rollback de vínculo fallido, cancelación y lectura posterior de resultados sin segunda exposición. Mantener los datos de test fuera de logs públicos y de cualquier exportación de entrenamiento.
5. Persistir comparaciones, atribuciones y revisiones, y exponer consultas de seguimiento sobre `RunStore`/SQLite. Simular corrección de etiqueta, fallo de juez y fallo del modelo como hipótesis distintas; exigir evidencia y revisión antes de enlazar una enmienda o regresión.
6. Ejecutar pruebas focalizadas y suite offline completa con `.venv` Python 3.13 y `ResourceWarning` como error; `compileall`, `uv lock --check --offline`, `git diff --check` y revisión de archivos nuevos. Documentar que fixtures y juez fake verifican el mecanismo, no eficacia ni causalidad real.

## Pruebas y aceptación

- Dos releases evaluadas con condiciones realmente iguales producen comparación `controlled`; un solo cambio no autorizado degrada a exploratoria o se rechaza, con motivo y dimensiones visibles.
- Un test sintético se abre una vez para toda la comparación; reintento, CAS obsoleto, resultado parcial o fallo de escritura no permiten otra apertura ni un segundo run confirmatorio sobre la misma familia.
- El fixture detecta la regresión crítica por caso/principio aunque mejore el promedio, mantiene N, inciertos y utilidad por separado, y no usa preferencias de IA como votos humanos.
- Ablaciones y atribuciones nunca cambian la release ratificada; el diagnóstico guarda evidencia exacta, incertidumbre, actor, revisión y comprobación posterior. Fallo de juez, dataset y modelo quedan diferenciados.
- Consultas de seguimiento reconstruyen manifests, refs y métricas desde un mismo proyecto y detectan artefactos ausentes/corruptos; no duplican el estado en un tracker paralelo.

## Riesgos y decisiones pendientes

- Los casos/rúbricas de CAI-17 están ligados a una release. La revisión humana del mapeo entre releases es condición para una comparación controlada; la coincidencia textual o un score no la sustituyen.
- No hay tracker nativo en este fork. El seguimiento local sobre `RunStore` cumple el recorrido auditable; el puente externo espera una API real. El operador con acceso a SQLite puede eludir controles de aplicación.
- Sin gold humano ni modelos reales no se valida la fidelidad del juez ni la generalización. Una atribución es hipótesis revisable, no prueba causal. CAI-21 debe bloquear el uso de test y de diagnósticos derivados de test como entrenamiento.

**Criterio de terminado:** comparación pareada auditada de releases y ablaciones, regresiones visibles por caso/principio, fallos revisados con evidencia y seguimiento local consultable, con exposición confirmatoria única y sin mutación normativa.

## Revisión de integridad posterior

La apertura y la lectura comprueban configuraciones, datasets, vínculos y alineaciones congelados; la lectura enlaza juicios y respuestas con los hijos exactos. Las preferencias verifican ambos casos y el seguimiento dev contrasta la identidad del juicio con el run. El diseño controlado compara también los campos sustantivos de casos y rúbricas y requiere el mismo permiso de procesamiento remoto. Los seguimientos revalidan el informe y cuentan con consultas públicas sujetas a permisos. Estas comprobaciones no establecen equivalencia semántica, causalidad ni autenticación fuerte; `end_to_end` sigue siendo la vía para diferencias que invalidan el diseño controlado.
