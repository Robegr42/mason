# Puente local de postentrenamiento (CAI-22)

CAI-22 consume paquetes aprobados de CAI-21 mediante `mason.constitution.training_data.bridge`. No entrena pesos, no produce un modelo adaptado y no crea un `EvalRun`. El consumidor `MockTrainer` comprueba el contrato de intercambio y registra una huella reproducible; un trainer real y la Task API siguen sin existir en este checkout.

## Contrato de lectura

`TrainingArtifactReader` recibe `project_id`, `dataset_id`, actor, `export_run_id` y ruta local. El run de exportación debe estar `completed`, ser de tipo `training-export` y referirse al mismo dataset. Su digest de salida es la raíz confiable para `manifest.json`; el llamante no puede sustituirlo con un hash calculado de archivos arbitrarios.

Antes de exponer un iterador, el lector revalida el manifiesto y cada candidato con el almacén CAI-21: release ratificada y digest exacto, revisión y aprobación vigentes, fuentes/licencias/permiso `training`, consentimientos, política y grupos protegidos. La nueva acción `consume_training` sobre `training_dataset` es opt-in; `export_training` no la concede. Un cambio de política frente al run de exportación, una retirada o una referencia obsoleta bloquean la lectura. La API de política incorpora la acción sin alterar permisos ya configurados; los proyectos deben asignarla explícitamente.

El lector usa `read_package` de CAI-21 con límites configurables de bytes totales y líneas (por defecto 32 MiB y 100 000). Rechaza symlinks, archivos no regulares, nombres extra, hashes o JSON no canónicos, schemas desconocidos, filas sin procedencia, splits distintos de `train` y filas `dev`/`test`. Solo `iter_records('sft')` e `iter_records('preferences')` entregan copias reconstruidas de registros verificados. El paquete no se copia a otro almacén.

## Ejecución simulada

`run_mock_post_training` requiere revisión esperada del proyecto, semilla, modelo base y revisión, tipos `sft`/`preferences`, run de exportación y ruta. `MockTrainer` cuenta filas y calcula hashes; no importa Torch, Transformers, PEFT ni usa red o GPU. Un `RunStore` hijo de clase `post-training-mock` conserva digest de entrada, configuración versionada, política, padre, modelo base, código/versión opcional, semilla, estado y digest del resultado. Un `PostTrainingRunRef` inmutable en la tabla CAI-21 conserva la configuración exacta y se consulta con `get_post_training_ref`; la referencia y la finalización del run se escriben en una transacción. La salida es `mock-training-result`, nunca `adapted-model`. La misma entrada y el mismo run son idempotentes; otra configuración con el mismo `run_id` se rechaza.

La validación final de permiso, proyecto y digest del paquete se hace en la misma transacción que marca el run como `completed`. Un fallo después de crear el run lo deja `failed` con diagnóstico sin texto privado y sin salida. Errores antes de crear el run no generan un run parcial. Los runs históricos conservan sus digests tras una retirada, pero nuevas lecturas quedan bloqueadas. La revocación no puede borrar copias externas ya distribuidas.

No se registra un `EvalRun` a partir del resultado del mock. Para evaluar un modelo adaptado real en el futuro, primero debe existir un trainer con contrato aprobado y un modelo identificable; después se usa el harness CAI-19/20 con protocolo y test independientes. Métricas de consumo o entrenamiento no demuestran adherencia constitucional.

## Verificación y límites

Las pruebas sintéticas cubren paquete completo, tipos separados, idempotencia, run hijo, referencia consultable, revocación, proyecto/actor incorrectos, corrupción, symlink, límites de lectura y fallo en la validación final. No prueban interoperabilidad con un trainer real. CAI-21 y CAI-22 comparten el esquema físico `0017`: CAI-22 usa `RunStore` y la tabla de artefactos CAI-21, sin nueva migración ni tracker paralelo.
