# Guía para agentes de Mason

## Contexto y fuentes de verdad

Mason es un fork en una etapa inicial. La intención del proyecto puede cambiar durante su desarrollo; el código del checkout y las decisiones explícitas del mantenedor prevalecen sobre la visión histórica del README y sobre las propuestas de las especificaciones.

Antes de modificar una parte del proyecto, leer los archivos pertinentes y comprobar qué existe realmente. No presentar una API, comando o función descrita en un documento como implementada sin verificarla en el código. Mantener separadas en la comunicación las capacidades actuales, las propuestas y las decisiones pendientes.

- `README.md`: visión original del flujo de ingestión, datos sintéticos, adaptación, evaluación y exportación. Describe numerosas funciones aún no implementadas.
- `CORPUS_PIPELINE_SPEC.md`: propuesta para curaduría documental, registro de fuentes, `DocumentIR`, vistas por finalidad y corpus.
- `MASON_CONSTITUTIONAL_AI_SPEC.md`: propuesta para ingeniería constitucional, revisión humana, evaluación y exportación de constituciones; depende de contratos documentales compartidos.
- `pyproject.toml`: configuración vigente de empaquetado y dependencias. `uv.lock` acompaña esa configuración.

Las dos especificaciones son documentos de diseño, no una orden de implementar todas sus fases ni prueba de que sus módulos existan. Al planificar un lote, contrastar sus contratos entre sí, con el checkout actual y con la dirección que indique el mantenedor. Registrar discrepancias antes de fijar una interfaz compartida.

## Estado del repositorio al crear esta guía

- Paquete Python `mason`, distribución `mason-ai`, Python >=3.13, Hatchling y entrada `mason = mason.cli:app`.
- CLI Typer en `mason/cli.py` con `web` y los comandos `chat`, `merge`, `export` y `constitution review`. `chat` usa Lingo con Transformers local o un perfil de API autorizado. `merge` fusiona un adaptador LoRA con PEFT. `export` en `mason/convert.py` termina en `NotImplemented`.
- CAI-01 añadió `mason/contracts/` (contratos documentales neutrales y JSON canónico) y `mason/constitution/core/` (IR constitucional, validación y serialización en memoria), con pruebas `unittest` en `tests/`. El detalle del contrato está en `docs/constitution/core-schema-v1.md` y el estado por lote en `docs/constitution/implementation-status.md`.
- CAI-02 añadió `mason/constitution/persistence/`: `SQLiteStore` (biblioteca estándar) detrás de los puertos `ConstitutionRepository`, `RunStore` y `PersistenceStore`, con migración física versionada, CAS por revisión/digest, aislamiento por `project_id`, eventos inmutables, validación de agregados/transiciones y manifiestos de run sin secretos. BeaverDB se evaluó y descartó en `docs/constitution/adr/0002-constitutional-persistence.md`; la API y los límites están en `docs/constitution/persistence.md`. El núcleo de CAI-01 no importa la persistencia.
- CAI-03 añadió `mason/constitution/sources/`: entrada UTF-8, puerto de lectura, inventario y verificación de spans; el lector curado es una frontera de confianza y el adaptador real de `DocumentIR` está pendiente. Ver `docs/constitution/sources.md`.
- CAI-04 añadió `mason/constitution/providers/` y `mason/constitution/prompts/`: puerto mínimo de proveedor, `FakeProvider` determinista, plantilla versionada `T-EXT-01`, validación estricta con evidencia, autorización remota previa a caché/proveedor, presupuestos y reintentos acotados, caché y registro en `RunStore`. `lingo-ai` se evaluó y el adaptador real queda diferido; ver `docs/constitution/providers.md`.
- CAI-05 añadió `mason/constitution/extraction/`: conversión de respuestas explícitas en `Candidate` 1.1 con ámbito, condiciones, excepciones y dudas, spans verificados, commits CAS y manifiesto local de cobertura enlazado al run. Las pausas explícitas se reanudan solo con digests coincidentes. El schema de `Candidate` 1.0 permanece legible; ver `docs/constitution/extraction.md`.
- CAI-06 añadió verificación de evidencia separada del estado del candidato (`EvidenceAssessment`), rutas opt-in de inferencia documental y valores (`extract_implicit`, `extract_values`), sugerencias de vacío `GapSuggestion` fuera del IR normativo y migración SQLite física `0002` con consultas append-only y CAS. La comprobación determinista es léxica y conservadora; el juicio semántico usa `T_VERIFY_01` y sigue siendo provisional (sin proveedor real ni gold humano). Ver `docs/constitution/verification.md`.
- CAI-07 añadió `mason/constitution/normalization/`: baseline léxico derivado, clusters exactos y pares/atomizaciones revisables con linaje completo, reporte de cobertura y migración SQLite física `0003` para un artefacto inmutable por run. No fusiona candidatos ni crea relaciones o principios; ver `docs/constitution/normalization.md`.
- CAI-08 añadió `mason/constitution/graph/`: proyección offline de revisiones y relaciones exactas, consultas por fuente/ámbito, obsolescencia, diagnósticos tipados de ciclos y exportación JSON canónica. Solo lee el repositorio; no asigna autoridad ni crea relaciones desde sugerencias CAI-07. Ver `docs/constitution/graph.md`.
- CAI-09 añadió `mason/constitution/conflicts/`: análisis provisional offline, testigos bajo hipótesis explícitas, opciones revisables y migraciones SQLite `0004` y `0005` con CAS. No verifica contradicciones semánticas ni autoriza resoluciones; ver `docs/constitution/conflicts.md`.
- CAI-10 añadió `mason/constitution/governance/`: política de roles local, cola reanudable, eventos y decisiones con CAS, aportaciones y linaje editorial, casos humanos y CLI de revisión; ver `docs/constitution/governance.md`. La identidad seleccionada no es autenticación fuerte.
- No hay todavía `mason run`, Task API general, pipeline operativo de corpus (`mason.data` sí contiene contratos DocumentIR), proveedor LLM remoto, embeddings, integración de seguimiento experimental, autenticación multiusuario ni puente de métricas al tracker. El adaptador local Transformers opt-in de CAI-18 no se descarga ni se ejecuta con pesos reales en la verificación normal. Sus menciones en el README o las especificaciones son objetivos de diseño.
- El README presenta Unsloth como opcional, pero `pyproject.toml` lo declara como dependencia directa. Verificar y acordar cualquier cambio transversal de empaquetado.

Actualizar esta sección cuando cambie materialmente la arquitectura para que no se convierta en una descripción obsoleta.

## Criterios de implementación

1. Trabajar en incrementos funcionales y comprobables. Para cada cambio, definir qué contrato se implementa, qué queda pendiente y cómo se verificó. No añadir árboles de módulos vacíos ni simulaciones que aparenten funciones terminadas.
2. Integrar las nuevas capacidades dentro del paquete y la CLI de Mason. Reutilizar contratos compartidos cuando existan; no crear un segundo extractor documental, un segundo sistema de experimentos, otra CLI raíz o un entrenador paralelo.
3. Mantener el núcleo de datos y constitución importable y utilizable sin cargar modelos, inicializar GPU, descargar pesos ni requerir una API remota. Cargar adaptadores y dependencias pesadas solo donde se necesiten.
4. En curaduría documental, **no ejecutar OCR** ni reconstruir caracteres mediante visión o generación. Preservar originales y marcar extracción parcial, incierta o irrecuperable. Una capa textual ya presente puede leerse según la política aplicable.
5. Separar extracción y calidad textual, permisos de uso, autoridad normativa y aprobación humana. Ninguna fuente adquiere permiso de entrenamiento o autoridad normativa por haber sido extraída correctamente. No enviar documentos privados a proveedores externos sin autorización explícita.
6. Preservar procedencia, revisiones, hashes y anclajes exactos en las fronteras entre curaduría, generación sintética, constitución, evaluación y entrenamiento. Los consumidores deben respetar finalidad, permisos y particiones de los artefactos; no inferir autorización a partir de su mera existencia.
7. Una constitución candidata o una evaluación automática no equivale a una release ratificada. La asignación de autoridad, la resolución final de conflictos normativos y la ratificación corresponden a personas autorizadas; las releases aprobadas son inmutables.
8. Antes de cambiar dependencias globales, APIs públicas o contratos entre subsistemas, explicar el motivo y el impacto de compatibilidad. Preferir una decisión explícita del mantenedor cuando el rumbo del fork o una política normativa no esté definido.

## Verificación y entrega

Para iterar, ejecutar `.venv/bin/python -W error::ResourceWarning -m unittest tests.quick` junto con los módulos afectados. Para la revisión integral, ejecutar `.venv/bin/python -W error::ResourceWarning -m unittest discover -s tests -t .`. En Linux con memoria suficiente, `TMPDIR=/dev/shm` acelera los temporales de SQLite. Para compartir preparación entre clases, usar bases sin métodos `test_*`. Mantener la selección rápida en `tests/quick.py`, fuera del patrón de descubrimiento.

La suite usa `unittest` de la biblioteca estándar bajo `tests/` (con Python 3.13; el `python3` del sistema puede ser 3.12 y no es el runtime soportado). Añadir pruebas enfocadas al comportamiento nuevo y a los límites relevantes cuando se implemente código. Usar fixtures sintéticos y proveedores falsos para pruebas de datos o constitución; evitar descargas de modelos, entrenamiento y llamadas de pago en la verificación normal. Ejecutar las comprobaciones disponibles para el alcance modificado y comunicar cualquier limitación o fallo preexistente.

Mantener el README y las especificaciones alineados con las decisiones aprobadas, sin reescribir la visión del proyecto por inferencia. Al entregar un cambio, indicar qué se implementó, qué se comprobó y qué decisiones siguen abiertas.

- CAI-11 incorpora síntesis y validación intrínseca offline en `mason/constitution/synthesis/`, con artefactos inmutables y migración SQLite física `0007`. La validación gobernada exige un informe vigente sin bloqueadores. Consultar `docs/constitution/synthesis.md`; el resultado no es una release ratificada.

- CAI-12 incorpora `mason/constitution/releases/`, migración `0008`, ratificación humana local y compilación reproducible; ver `docs/constitution/releases.md`. La publicación pública permanece deshabilitada sin un contrato de permisos y redacción.

- El gate offline CAI-12 también incluye extracción implícita y normalización reales y una demostración sintética reanudable `mason constitution mvp-demo`; las decisiones siguen siendo explícitas. Ver `docs/constitution/releases.md`.

- CAI-13 añade captura local de preferencias, consentimiento y splits congelados en `mason/constitution/preferences/` y migración `0009`. Ver `docs/constitution/preferences.md`; no hay exportador DPO ni autenticación multiusuario.

- CAI-14 añade bloques ICAI offline en `mason/constitution/icai/`, con plantilla `T-ICAI-01`, selección por dev y apertura única de test por experimento en la migración `0010`. Solo usa `FakeProvider`; ver `docs/constitution/icai.md` para límites de aislamiento y revisión.

- CAI-15 incorpora GCAI offline en `mason/constitution/gcai/`, permisos por finalidad, comparación ICAI/GCAI congelada y migración `0011`. Ver `docs/constitution/gcai.md`; razones y valores son insumos privados, y las propuestas requieren revisión humana.

- CAI-16 añade rondas de aprendizaje activo y deliberación local opt-in en `mason/constitution/active_learning/`, integra `active_inquiry` en la cola CAI-10 y usa la migración física `0012`. Ver `docs/constitution/active-learning.md`; no hay autoridad automática ni acceso de selección a test.

- CAI-17 incorpora casos y rúbricas revisables, datasets por familia y protocolos de evaluación en `mason/constitution/evaluation/`, con migración física `0013`. Ver `docs/constitution/evaluation-cases.md`; CAI-18 amplía el paquete con jueces y métricas offline.
- CAI-18 añade juicios por principio (`T-JUDGE-01`), comparación A/B ciega en dos órdenes (`T-JUDGE-AB-01`), etiquetas humanas de calibración, métricas conductuales con denominadores/intervalos y reportes inmutables en `mason/constitution/evaluation/`, con migración física `0014`. Incorpora `LocalTransformersProvider` opt-in (carga perezosa, rutas locales, `local_files_only=True`, sin `trust_remote_code`) y el contrato `EvaluationTransmission`; los proveedores remotos siguen denegados sin permisos de evaluación para todos los insumos. Ver `docs/constitution/judging.md`; CAI-19 amplía la evaluación de inferencia; siguen sin proveedor remoto ni calibración con gold humano real.

- CAI-19 incorpora inferencia en `mason/constitution/inference/` y migración `0015`. La ejecución usa proveedores sintéticos en pruebas, deniega modelos objetivo remotos y rechaza límites monetarios estrictos hasta contar con reservas verificables. El manifiesto raíz usa RunStore y la apertura y el vínculo de test son atómicos; la suite offline pasó 361 pruebas; consultar `plans/cai-19-compilacion-prompts-evaluacion-inferencia.md`.

- CAI-20 incorpora protocolo y gate pareado de test, comparación de releases y ablaciones aprobadas, métricas y preferencias humanas separadas, atribuciones revisables y seguimiento local; migración física `0016`. El diseño controlado exige fuentes y revisiones exactas; las ablaciones solo omiten reglas aisladas sin excepciones ni restricciones duras. No hay tracker externo ni equivalencia semántica automática. Ver `docs/constitution/comparisons.md`.

- Corpus lote 02 añade `mason/data/`: DocumentIR 1.0/1.1, snapshots canónicos, registro de extractores y resolución exacta de evidencia; ver `docs/data/document-ir.md`. No hay parsers reales ni adaptador de producción a Constitution.

- CAI-21 añade candidatos y paquetes locales SFT/preferencias en `mason/constitution/training_data/`, consentimiento de casos, revisión CAI-10 y migración física `0017`; ver `docs/constitution/training-data.md`. La generación utiliza solo `FakeProvider`, el intercambio es provisional y no hay trainer ni compatibilidad de consumidor verificada.

- CAI-22 añade un lector revalidado de paquetes CAI-21 y un consumidor local `MockTrainer` con run hijo en `RunStore`, sin migración física nueva; ver `docs/constitution/post-training-bridge.md`. No entrena modelos, el mock no crea `EvalRun` ni verifica compatibilidad con un trainer real.

- CAI-23 añade formalización proposicional finita revisada y selección candidata por grafo en `mason/constitution/formalization/` y `mason/constitution/graph/`, con migración física `0018` y comparación pareada CAI-20. La fidelidad es revisión humana local; los resultados no establecen consistencia de la prosa ni crean autoridad. La proyección usa casos `train/dev` autorizados y la selección se congela antes de test. Ver `docs/constitution/formalization.md`.

- CAI-24 añade `mason/constitution/modules/`: manifiestos de núcleo y overlay, política de composición congelada con reglas `precedence`/`exception_scope` revisadas, vista candidata determinista con colisiones/dependencias/conflictos/ámbito, revisión y autoridad explícitas, borrador CAI-11 enlazado y release CAI-12 con `module_lineage`, variantes idiomáticas con revisión/fallback/error, proyección opcional en `inference/{selection,compiler}.py` y evaluación provisional por módulo/idioma. Migración SQLite física `0019` en `persistence/modules.py` y `migrations/m0019_modules.py`; la integración conserva `0017` (CAI-21) y `0018` (CAI-23) antes de `0019` y `apply_migrations` falla cerrado ante historia intermedia ausente. No hay traducción remota, normalización Unicode ni gold humano por idioma. Ver `docs/constitution/modules.md`.

- CAI-25 mejora la CLI local de revisión y conflictos en `mason/constitution/governance/query.py` y `governance/cli.py`: `review list`/`detail` con política, autoría, vigencia, evidencia autorizada, aportaciones/versiones, casos/disenso, decisiones, eventos, conflictos/testigos y diferencias; `review reopen` crea tarea nueva sin sobrescribir; `review guide` es interactivo opt-in con confirmación y cancelación sin decisión; errores CAS/históricos legibles con indicación de reapertura. Contenido `private`, evaluación y entrenamiento quedan ocultos por defecto (estos dos últimos solo con `--purpose` y permiso/vigencia; los casos/rúbricas vinculados a split `test` se deniegan siempre sin consumir `open_test_once`, y los campos de texto libre/evidencia de objetivos ocultos se redactan). Sin autenticación, multiusuario, votos, quórum ni nuevas migraciones; la autoridad humana CAI-10/12 permanece separada. Ver `docs/constitution/ux.md`.

- CAI-26 añade `mason/web/` y `mason web`: servidor HTTP de biblioteca estándar solo en `127.0.0.1`, vista de revisión CAI-25, formularios para comandos existentes, catálogo avanzado de servicios de aplicación y trabajos efímeros en subprocessos con cancelación. Requiere origen/CSRF, restringe rutas a una raíz local y no inicia modelos al arrancar. Los métodos directos de `SQLiteStore` se inventarían pero no son ejecutables desde HTTP; el exportador GGUF sigue sin implementación. No se añaden migraciones, dependencias, autenticación o multiusuario. Ver `docs/web/usage.md`, `docs/web/parity.md` y `docs/web/adr-0001-local-web.md`.

## Actualización posterior a CAI-26

- `mason/conversation.py` crea una aplicación Lingo 2.2.1 por conversación de CLI o web. El motor local usa exclusivamente archivos del equipo y desactiva código de modelo personalizado. Los perfiles de API requieren consentimiento y autorización explícita de cada versión constitucional y sus fuentes. Ver `docs/web/usage.md`. La vista web deriva componentes de Playground. El proveedor de generación estructurada de CAI-04 mantiene su contrato propio.
- La plantilla de CAI-19 1.1 incluye relaciones y ámbito. CAI-24 requiere dos contadores fijados en protocolos 1.1. Las versiones históricas siguen legibles. CAI-18 exige independencia efectiva en todos los emparejamientos para el estado calibrado.
- Para modelos externos adaptados existe `training_data/adapted.py`. Verificar el manifiesto, el checkpoint y el protocolo antes de usar el evaluador CAI-19. El entrenamiento sigue siendo externo.
