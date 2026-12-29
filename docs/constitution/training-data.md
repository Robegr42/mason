# CAI-21: datos locales de entrenamiento

`mason.constitution.training_data` construye candidatos y paquetes locales desde entradas `train`, con revisión humana y revalidación. No entrena modelos ni demuestra alineamiento. El intercambio JSONL 1.0 es un contrato local provisional: **no se ha verificado compatibilidad con un trainer de Mason**, que sigue sin existir.

## Entradas y autorización

Los lectores `evaluation.splits.read_training_split` y `preferences.splits.read_training_split` verifican el split congelado, las huellas de familias protegidas y los puentes transitivos entre grupos. Las huellas protegidas se consultan sin abrir el contenido de los casos `dev` o `test`. La comprobación léxica y de grupos es conservadora y no demuestra ausencia de paráfrasis contaminantes.

Un caso requiere revisión vigente de caso y rúbrica, release ratificada exacta no retirada, fuentes aceptadas con licencia y permiso explícito `training`, y consentimiento de entrenamiento del autor para la revisión y el dataset exactos. `training_data.consent.record_case_consent` registra una concesión o retirada con CAS; `evaluation_consent` no equivale a ese consentimiento. Las aportaciones personales enlazadas requieren también un permiso GCAI explícito `training`. La identidad local seleccionada no es autenticación fuerte.

Para preferencias, se requiere además el consentimiento vigente `training` de la anotación, visibilidad de proyecto, escenario y familia iguales al caso, texto del prompt igual y documento enlazado a una fuente exacta del caso. Se emplean los IDs canónicos de respuestas, no el orden A/B. Empate, abstención, `both_bad`, `not_applicable` y respuestas idénticas no producen candidatos binarios. Los informes de selección registran códigos y conteos para los datasets de preferencias examinados; se pueden pasar datasets adicionales a `build_dataset` mediante `preference_datasets`.

## Construcción y revisión

`repository.register_preference_candidate` deriva preferencias humanas desde los lectores autorizados. `generation.generate` usa únicamente `FakeProvider` local y `T-TRAINING-01` 1.0, seguida por `T-JUDGE-01`: produce candidatos SFT de instrucción, crítica y revisión, además de un par contrastivo; guarda respuesta inicial, crítica observable breve, revisión, variante negativa, runs, modelos, versiones, uso y juicio. Exige un caso aplicable de una vuelta y un principio; otros casos se rechazan. El juicio automático es provisional y evalúa la respuesta revisada; cada candidato, incluida la crítica, requiere una tarea CAI-10 reclamada y aprobación humana explícita de aplicabilidad, utilidad y cumplimiento. La revisión separa autores y anotadores cuando la política lo exige.

`datasets.build_dataset` registra un manifiesto inmutable `validated`, sus inclusiones, rechazos y conteos en SQLite, con un run de `RunStore`. Revalida cada candidato y aprobación. El manifiesto también requiere revisión humana propia mediante `review.queue_dataset` y `review.review_dataset`; ninguna aprobación convierte una evaluación automática en gold. Cada cambio de consentimiento, fuentes, release, agrupación, política o revisión pertinente se revalida al preparar el paquete y puede invalidar el manifiesto.

La CLI disponible bajo `mason constitution training` incluye `consent-case`, `candidate-preference`, `build`, `queue`, `review` y `export`. El reclamo de tareas usa la CLI CAI-10 existente. La generación con proveedor falso se invoca mediante la API Python; no hay proveedor remoto ni llamada a modelos reales en este flujo.

## Paquete y lector

`export.export_dataset` exige el manifiesto validado, revisión humana vigente y permiso `export_training`. Escribe `sft.jsonl`, `preferences.jsonl`, `provenance.jsonl` y `manifest.json`. Las líneas JSON son UTF-8 canónico con salto final. SFT contiene exclusivamente `messages` y `response`; preferencias contiene `prompt`, `chosen` y `rejected`. El sidecar vincula cada fila a candidato, IDs de respuestas humanas, revisiones, grupo, fuentes, licencias, digests de permisos y consentimiento, y linaje de generación y juicio. El manifiesto de paquete marca `training_ready`, incluye SHA-256 y tamaños de los archivos, y fija `compatible_with_mason: false`.

La exportación abre las rutas sin seguir symlinks, escribe en un directorio temporal privado, sincroniza archivos y directorios y publica con `renameat2` sin sobrescritura. El mismo run y contenido es idempotente; un paquete existente distinto o incompleto se rechaza. `export.read_package(path, expected_manifest_digest=...)` requiere el digest del manifiesto obtenido por un canal confiable y comprueba framing, versión, campos, hashes, correspondencia de filas y procedencia y ausencia de otros splits. La comprobación de integridad no vuelve a consultar el almacén: la autorización se revalida durante la exportación.

SQLite y el directorio de salida son recursos distintos: una interrupción del proceso después del renombrado y antes de completar el run puede dejar un paquete sin run completado. No debe tratarse como exportación registrada; comprobar el run y su digest antes de distribuirlo. Una copia ya distribuida no se puede revocar mediante SQLite; la retirada bloquea nuevas exportaciones, no borra copias.

No se añaden dependencias globales ni se descarga ningún modelo. Los ejemplos sintéticos y `FakeProvider` no prueban calidad ni utilidad real. La publicación pública, el procesamiento remoto y el puente con un trainer real permanecen pendientes.
CAI-22 añade un consumidor local simulado de estos paquetes; ver [puente de postentrenamiento](post-training-bridge.md). La compatibilidad con un trainer real permanece pendiente.
