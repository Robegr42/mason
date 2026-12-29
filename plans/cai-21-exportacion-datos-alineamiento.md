# CAI-21 — Datos de instrucción, SFT y preferencias

**Estado:** implementado y verificado offline. Ver `docs/constitution/training-data.md` para el contrato y sus límites reales.

**Fuente:** `MASON_CONSTITUTIONAL_AI_SPEC.md` §9.1, §11.4, §12.2, §13.3 y §17 (CAI-21); `CORPUS_PIPELINE_SPEC.md` §12.3 y contrato de grupos/contaminación. **Dependencias:** CAI-13 (preferencias y consentimiento), CAI-17 (splits/casos), CAI-20 (diagnóstico y control de regresión), y releases CAI-12. CAI-22 hará el puente con un consumidor real.

## Objetivo y punto de partida

Producir paquetes locales, versionados y revisados para `training_sft` y `training_preferences`, con ejemplos de crítica/revisión y pares contrastivos cuando su procedencia y autorización lo permitan. El paquete debe explicar qué se incluyó, qué se descartó y por qué; no invoca entrenamiento ni declara alineamiento por sí mismo.

Al iniciar este lote, el checkout ya contenía `mason.data` con DocumentIR, snapshots y resolución de evidencia, pero no un generador sintético compartido, un trainer ni un schema SFT/DPO consumido por Mason. El README describe estos últimos como visión. CAI-13 conserva pares A/B, anotaciones, finalidad `training` y retiradas, pero `create_dataset` solo congela propósitos `induction`/`evaluation`; sus lecturas `train` no conceden permiso de entrenamiento. CAI-17 separa casos `train/dev/test`; CAI-19 produce `EvalRun` de `dev/test`, por lo que sus respuestas y críticas **no** se pueden renombrar como training. CAI-20 puede contener diagnósticos derivados de test y tampoco los habilita para entrenamiento. La versión física de partida era `0016`; CAI-21 añade `0017`.

## Impacto arquitectónico y contratos

- Definir un contrato local v1 de intercambio JSONL (`messages`/`response` para SFT; `prompt`/`chosen`/`rejected` para preferencias) con sidecar de procedencia, permisos, revisión, grupo y digests. Usar un adaptador/validador de consumidor versionado; no afirmar compatibilidad con una API de entrenamiento ausente. Al aparecer el consumidor real, comparar sus campos y semántica antes de marcar `compatible_with_mason`. No crear un trainer paralelo ni modificar `mason.chat` o comandos de modelo.
- Crear `TrainingExampleCandidate` y `TrainingDatasetManifest` inmutables, con tipo, split `train`, release y digest ratificados, grupo/familia, IDs/digests de fuentes, escenario, anotación o generación, origen `human`/`ai`/`synthetic_fixture`, modelo/plantilla/versiones y estado de revisión. El manifiesto guarda conteos por origen/tipo y descartes por código, hashes de cada shard, configuración y estado `draft`/`validated`/`training_ready`; no incluye claves, rutas privadas ni afirmaciones de permiso implícito.
- Leer únicamente el split `train` desde los lectores CAI-13/17. Revalidar en el momento de construir y exportar: consentimiento vigente para `training` de cada anotación, permiso de fuente para finalidad `training`, visibilidad/actor, licencia/política explícita, release ratificada con digest exacto y linaje de todos los derivados. Si cambia una corrección, retirada, fuente, grupo o política, o no se puede verificar ese digest de release, el manifiesto previo queda histórico y la exportación falla cerrada. No usar `dev`, `test` ni paráfrasis, razones, resúmenes o diagnósticos derivados de familias protegidas.
- Para preferencias, derivar elegido/rechazado desde **IDs canónicos de respuesta**, nunca de la etiqueta visual A/B. Excluir `tie`, `abstain`, `both_bad`, `not_applicable`, respuestas idénticas, elecciones corregidas/retiradas, casos sin permiso, pares que cruzan grupos y respuestas cuya calidad/utilidad no cumple criterios revisados. Guardar cada razón de exclusión; una mayor seguridad superficial no basta para etiquetar `chosen` si la utilidad falla.
- Generar nuevos ejemplos de instrucción, crítica/revisión y pares contrastivos solo desde escenarios `train` autorizados, con plantillas versionadas y `FakeProvider` para pruebas. Reutilizar puertos de CAI-04/19 y juicio CAI-18 para validar estructura, aplicabilidad, utilidad y cumplimiento, sin convertir un juicio automático en aprobación humana. Conservar respuesta inicial, crítica observable breve, revisión, modelo, uso y refs; no solicitar ni exportar razonamiento privado. Una variante negativa controlada es dato etiquetado y revisado, no texto normativo.
- Integrar revisión humana CAI-10 para candidatos y manifest de dataset, con separación de autores cuando aplique. `training_ready` solo tras schema válido, permisos/consentimiento vigentes, descontaminación y aprobación explícita; el estado no promete eficacia del entrenamiento. La publicación pública y transmisión remota permanecen deshabilitadas sin contrato propio.
- Exportar localmente con rutas relativas seguras, JSON canónico UTF-8 por línea, sidecar y `manifest.json` con SHA-256; escritura a directorio temporal, `fsync` y renombrado atómico sin sobrescribir un paquete distinto. Repetir el mismo digest/configuración es idempotente. No mezclar shards de evaluación ni incluir test en un paquete de entrenamiento. Registrar run, exclusiones y salida en `RunStore`/SQLite con CAS, sin segundo tracker.

## Operaciones de archivos previstas

| Operación | Ruta orientativa | Responsabilidad |
|---|---|---|
| Crear | `mason/constitution/training_data/{models,inputs,generation,validation,export}.py` | Candidatos, procedencia, generación train-only, reglas SFT/preferencias y paquetes locales. |
| Actualizar con compatibilidad | `mason/constitution/preferences/{splits,service}.py`, `mason/constitution/evaluation/splits.py` | Lector de train que revalida finalidad `training` y bloqueo transversal de grupos sin abrir test. |
| Actualizar | `mason/constitution/governance/{models,store,review}.py` | Permiso y decisión para aprobar ejemplos/dataset, CAS y separación de autores. |
| Crear/actualizar | `mason/constitution/persistence/migrations/m0017_training_data.py`, `migrations/__init__.py`, `sqlite.py`, puertos de persistencia | Artefactos append-only, consultas, estado/digest y migración; confirmar versión posterior a CAI-20. |
| Crear | `tests/constitution/test_{training_inputs,training_generation,training_export}.py` | Inclusión/descarte, autorización, contaminación y compatibilidad de formato. |
| Crear/actualizar al ejecutar | `docs/constitution/training-data.md`, `implementation-status.md`, `persistence.md`, `AGENTS.md` y este plan | Schema v1, límites reales, instrucciones de importación y evidencias. |

## Pasos de ejecución

1. Inventariar cualquier consumidor SFT/preferencias que haya aparecido. Si sigue ausente, congelar el schema local v1 y un lector de contrato de prueba, marcando la compatibilidad con el consumidor futuro como pendiente; no añadir dependencias ni API de entrenamiento especulativas.
2. Preparar fixture sintético con release ratificada, fuente con permiso de entrenamiento, anotación binaria con consentimiento, una retirada, empate, respuesta idéntica, grupo `dev`, familia `test` y documento relacionado. Congelar los grupos antes de generar; definir razones esperadas de inclusión/descarte.
3. Implementar lecturas train-only y validación de permisos/linaje. Rechazar anotación sin `training` aunque tenga `induction`, fuente permitida solo para evaluación, familia relacionada con test y cambios posteriores al manifiesto. No leer test para decidir qué generar.
4. Crear candidatos SFT y preferencias, y generación opt-in de crítica/revisión/pares contrastivos en train. Validar salida y utilidad; guardar todas las etapas, datos fallidos y costes. Una respuesta inválida o juicio incierto se descarta o envía a revisión, nunca se convierte en `chosen` por defecto.
5. Incorporar revisión CAI-10, manifest y exportación atómica. Probar que solo un dataset validado y aprobado adquiere `training_ready`, que el lector de contrato reconstruye cada registro y que la revocación previa a exportar bloquea el paquete.
6. Ejecutar pruebas focalizadas y suite offline completa con `.venv` Python 3.13 y `ResourceWarning` como error; `compileall`, `uv lock --check --offline`, `git diff --check` y revisión de archivos nuevos. No descargar modelos, transmitir datos ni invocar un trainer.

## Pruebas y aceptación

- El fixture exporta SFT y preferencias `train` con IDs/digests, release, procedencia, grupo y permisos verificables; cada descarte tiene código y conteo. Chosen/rejected son distintos, aplicables y aprobados, independientemente del orden A/B mostrado.
- `dev`, `test` y derivados de test quedan fuera incluso si una API local puede consultarlos; un puente de grupos nuevo, consentimiento retirado, fuente sin permiso de `training` o release distinta produce rechazo explícito. Ninguna ruta de exportación llama `open_test_once`.
- Crítica/revisión conserva respuesta inicial, juicio, motivo observable, revisión y uso; los datos automáticos permanecen candidatos hasta revisión humana. La ausencia de gold o utilidad impide afirmar calidad de entrenamiento.
- Paquetes idénticos reproducen hashes y bytes; rutas inseguras, symlinks, archivo incompleto, schema desconocido y CAS obsoleto fallan sin paquete `training_ready` falso. El lector de contrato rechaza campos faltantes/desconocidos y contaminación de splits.
- La suite importa el núcleo y el exportador sin Torch/Transformers/Unsloth ni llamada a entrenamiento; no cambia dependencias globales por este lote.

## Riesgos y decisiones pendientes

- La compatibilidad con el trainer real no puede validarse mientras no exista su contrato en el fork. El schema local es un intercambio provisional; CAI-22 hará el adaptador y la prueba con consumidor cuando esté disponible.
- SQLite local no autentica al operador ni elimina físicamente registros retirados. Un export ya distribuido no puede revocarse por software local; registrar digest y política de retención, y bloquear nuevas exportaciones tras retirada.
- Detección léxica y grupos heredados no prueban ausencia absoluta de paráfrasis contaminantes. No tratar diagnósticos de fallos observados en test como prompts de entrenamiento; generar escenarios nuevos de train con linaje separado.

**Criterio de terminado:** paquetes SFT/preferencias locales, versionados, aprobados y reproducibles desde `train` autorizado, con procedencia/descarte verificables, protección de test y ningún trainer invocado.
