# CAI-22 — Puente de datos constitucionales a postentrenamiento

**Estado:** implementado como puente local con `MockTrainer`; ver `docs/constitution/post-training-bridge.md` para contrato y límites.

**Fuente:** `MASON_CONSTITUTIONAL_AI_SPEC.md` §12.2, §13.2, §14 y §17 (CAI-22); `CORPUS_PIPELINE_SPEC.md` §12.3. **Dependencia:** CAI-21 debe entregar paquetes SFT/preferencias con esquema, permisos y splits verificables. CAI-20 aporta reportes de comparación para evaluación posterior, no etiquetas de entrenamiento.

## Objetivo y punto de partida

Conectar los paquetes de CAI-21 con el futuro consumidor de Synthetic Data & Post-training de Mason mediante un contrato de lectura y una demostración offline con entrenador falso. El puente reproduce configuración e IDs, registra el resultado y permite evaluar posteriormente un modelo adaptado sin ejecutar entrenamiento en la suite normal.

Al iniciar el lote, el checkout ya contenía `mason.data` con DocumentIR y CAI-21 implementado sin commit, con un esquema local de intercambio SFT/preferencias. Siguen ausentes `mason run`, Task API, un trainer y un tracker externo pese a las referencias del README. SQLite/RunStore constitucionales son la fuente actual de manifiestos y runs. El puente prueba ese contrato local sin afirmar compatibilidad con un trainer que todavía no existe.

## Impacto arquitectónico y contratos

- Definir un `TrainingArtifactReader`/`PostTrainingConsumer` pequeño y versionado, dentro de Mason, que acepte solo `training_sft` o `training_preferences` de CAI-21. Verificar `record_type`, schema, proyecto, release/digest, propósito `training`, política, consentimiento vigente cuando se solicita consumir, split `train`, grupos, archivos y SHA-256 antes de entregar iteradores de registros. Rechazar `eval_cases`, test, dev, corpus textual sin adaptación y paquetes incompletos. No inferir permiso a partir de la existencia del archivo.
- Mantener un único propietario por artefacto: CAI-21 escribe el paquete y su manifest; el puente solo consume y registra un `PostTrainingRunRef`/run hijo con IDs, digests, modelo base/revisión, configuración, código, semilla declarada, estado y diagnósticos. No copiar respuestas privadas al tracker ni duplicar manifests en otra base. Si se retira consentimiento después de congelar un paquete, nuevas lecturas fallan; un run histórico queda trazable según la política de retención.
- Añadir un adaptador `MockTrainer` únicamente para integración offline: lee y valida registros, devuelve uso/resultado sintético y permite comprobar que el mismo paquete/config produce el mismo digest de entrada. Un adaptador a un trainer real se añade solo cuando exista su API; no crear un segundo trainer ni importar Torch/Transformers/PEFT al importar el puente.
- Un resultado post-training **no** es por sí solo un `EvalRun` de CAI-19: enlazar un modelo adaptado y su run de entrenamiento a una evaluación CAI-19/20 posterior, con protocolo, dataset y test independientes. Registrar resultados como `EvalRun` solo si se ejecuta el harness real y pasan sus controles; nunca fabricar cumplimiento conductual desde métricas de entrenamiento o del mock.
- Mantener la integración Python como ruta principal. Cuando exista Task API, ofrecer un adaptador mínimo que traduzca entradas y salidas manifestadas sin abrir una CLI raíz u orquestador paralelo. No modificar `mason chat/merge/export` ni dependencias globales por defecto.

## Operaciones de archivos previstas

| Operación | Ruta orientativa | Responsabilidad |
|---|---|---|
| Crear | `mason/constitution/training_data/bridge.py` o `mason/integration/constitutional_training.py` | Puerto y lector validado de paquetes CAI-21; elegir ubicación según el consumidor real. |
| Crear | `mason/constitution/training_data/mock_consumer.py` | Fixture de consumo sin pesos, red ni optimización. |
| Crear/actualizar | `mason/constitution/persistence/` y siguiente migración física si hace falta | Referencia de run, CAS, consulta por proyecto y digest; confirmar versión después de CAI-21. |
| Actualizar solo si existe | Task API/tracker nativos de Mason | Adaptador idempotente hacia la API comprobada; nunca simular integración inexistente. |
| Crear | `tests/constitution/test_training_bridge.py`, fixtures de paquete CAI-21 | Lectura, filtros, corrupción, revocación, reproducibilidad y ausencia de imports pesados. |
| Crear/actualizar al ejecutar | `docs/constitution/post-training-bridge.md`, `implementation-status.md`, `AGENTS.md` y este plan | Contrato, frontera con trainer, verificación y límites reales. |

## Pasos de ejecución

1. Reinspeccionar el checkout al comenzar: localizar contrato de CAI-21 y cualquier consumidor/Task API/tracker nuevo. Si sigue ausente, fijar un lector de contrato local y señalar la compatibilidad real como pendiente.
2. Construir fixture con paquete SFT y preferencias `train` aprobado, más paquetes `dev`, `test`, hash alterado, schema desconocido, permiso retirado y proyecto distinto. Antes de invocar al mock, validar rutas seguras, integridad y permisos.
3. Implementar el lector por iterador con límites de bytes/líneas y `MockTrainer` determinista. Registrar run hijo y referencias atómicas o reconciliables; un fallo parcial conserva diagnóstico y no produce un estado `completed` falso.
4. Enlazar opcionalmente un modelo resultado a una evaluación existente mediante referencia versionada. La prueba debe mostrar que el `EvalRun` solo aparece tras pasar por el harness CAI-19 y que el paquete de entrenamiento nunca incluye test.
5. Ejecutar pruebas focalizadas y suite offline completa con Python 3.13 y `ResourceWarning` como error, `compileall`, `uv lock --check --offline`, `git diff --check` y revisión de archivos nuevos. No instalar ni descargar modelos ni ejecutar un trainer real.

## Pruebas y aceptación

- El mock consume manifest, IDs, digests, split y configuración de CAI-21 y reproduce la misma huella con entradas iguales; cambio de un byte, schema o política falla antes del consumo.
- Test/dev y familias relacionadas no llegan al iterador de entrenamiento; retirada de consentimiento, proyecto cruzado o path inseguro bloquean el run sin exponer contenido.
- La ejecución registra linaje y estado en RunStore sin fabricar `EvalRun` ni afirmar calidad del modelo. Un resultado adaptado puede evaluarse después con protocolo independiente.
- Importar el puente no carga bibliotecas de entrenamiento; no se invoca `mason run`, PEFT ni GPU en pruebas.

## Riesgos y decisiones pendientes

- La integración con un trainer, Task API o tracker real requiere que sus contratos aparezcan y se apruebe su frontera; el mock solo demuestra interoperabilidad del formato.
- Un permiso revocado no borra paquetes históricos distribuidos. Documentar retención y bloquear nuevas lecturas/exportaciones según la política vigente.
- El resultado del entrenamiento y la adherencia constitucional son medidas diferentes; CAI-20 puede comparar modelos solo después de una evaluación válida.

**Criterio de terminado:** un consumidor de prueba lee paquetes CAI-21 verificados y registra un run reproducible; los test están excluidos, no hay entrenamiento real y el puente a APIs futuras queda explícito.
