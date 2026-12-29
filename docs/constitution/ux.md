# Revisión local y disenso en la CLI (CAI-25)

CAI-25 mejora el recorrido local de revisión y conflictos sobre la cola CAI-10, los conflictos CAI-09 y la deliberación CAI-16. **No hay servidor web, autenticación ni colaboración multiusuario en este lote.** El operador elige el ID de actor; esa selección no autentica a una persona. La interfaz web local queda para CAI-26 y el multiusuario sigue pendiente de una instrucción expresa.

## Superficie de CLI

Los comandos y argumentos no interactivos existentes se conservan:

- `mason constitution review list DATABASE PROJECT ACTOR [--state ESTADO]` añade prioridad, objetivo/digest, política vigente, autoría conocida, motivo, fuentes/spans, opciones, resumen de conflicto y diagnóstico de vigencia a los campos previos.
- `mason constitution review detail DATABASE PROJECT TASK ACTOR [--purpose induction|evaluation|training]` devuelve la tarea y su contexto de solo lectura: política, autoría, frescura, objetivo, evidencia autorizada, conflicto/testigos, aportaciones, casos, decisiones, eventos y diferencias.
- `claim`, `defer`, `resume` y `decide` mantienen sus argumentos explícitos (actor, evento, razón/justificación y revisión esperada). Siguen usando `transition_review_task` y `submit_review`, con CAS y autoridad humanas.
- `mason constitution review reopen DATABASE PROJECT OLD_TASK NEW_TASK ACTOR EVENT REASON EXPECTED_REVISION [--target-id ID] [--priority N]` crea una tarea nueva sobre el objetivo vigente sin modificar la tarea anterior. Se usa cuando una tarea quedó histórica por cambio de política, objetivo o fuente; `--target-id` permite apuntar a una revisión sucesora cuando la anterior es histórica. Una tarea todavía activa no se “reabre” con este comando.
- `mason constitution review guide DATABASE PROJECT ACTOR [--task TASK]` es el recorrido interactivo opt-in. Lista tareas si no se indica `--task`, muestra el detalle, pide acción/evento/razón/decisión/revisión esperada explícitos y exige confirmación con valor predeterminado negativo. No preselecciona aprobación ni ninguna otra decisión; cancelar o rechazar la confirmación no escribe nada. Las mismas operaciones de aplicación se invocan que en los comandos no interactivos.

`detail --purpose` solo sirve para revelar contenido restringido de evaluación o entrenamiento cuando la finalidad coincide, el actor tiene el rol/permiso vigente, la visibilidad/consentimiento lo permiten y la validación de vigencia del servicio correspondiente pasa. Sin `--purpose`, esos objetivos muestran únicamente metadatos mínimos.

## Consulta autorizada, visibilidad y permisos

El servicio de consulta es `mason/constitution/governance/query.py`. La CLI no ejecuta consultas SQLite por su cuenta ni escribe para presentar. Las lecturas pasan por las comprobaciones de dominio:

- **Aportaciones (`StatementInput`)**: las versiones enlazadas por linaje editorial se muestran completas (texto, canal, objeciones) solo si el actor puede verlas según `_gov_check_statement_visibility`. La autoría propia ve sus versiones privadas; para otros actores, una aportación privada, sin consentimiento o con una versión posterior que retira consentimiento muestra solo metadatos mínimos (`statement_id`, autor, visibilidad, consentimiento, versión/digest, indicador de texto/objeciones ocultos) y nunca filtra texto ni objeciones.
- **Casos y disenso**: `CaseDecision` relacionados con el objetivo o conflicto muestran hechos, resultado, justificación, alternativas, disenso y vigencia (`case_is_current`); no se transforman en precedente ni en decisión automática.
- **Decisiones y eventos**: se listan `ReviewDecision` y eventos de auditoría de la tarea con sus razones, justificaciones y cambios. Las transiciones y decisiones humanas quedan como historial inmutable. Cuando el objetivo de evaluación/entrenamiento permanece oculto, los eventos se reducen a metadatos seguros y sus textos libres (motivo, evento, etc.) se redactan.
- **Conflictos y testigos**: para objetivos `conflict` se exponen el registro actual, los análisis CAI-09 (con `run_current` si puede calcularse), razones, opciones/sugerencias, referencias de fuente con marca de autorización y testigos con sus hipótesis y validez. Son artefactos provisionales y no decisiones.
- **Evidencia**: cada fuente/span de la tarea se comprueba con `_gov_check_task_sources`; los extractos solo aparecen si la fuente y el span están autorizados. Un span sin extracto se muestra como `excerpt: null` y `excerpt_available: false`; no se inventa texto.
- **Diferencias**: cuando el servicio puede obtenerlas, se muestran cambios de campos entre una revisión y su padre o entre las revisiones de un conflicto. Si no existe diff estructural para el tipo de objetivo, se declara la limitación.
- **Datos de evaluación/entrenamiento**: permanecen ocultos por defecto (`content_visible: false`, `metadata_only: true`) con metadatos mínimos. Solo con `--purpose` explícito y comprobaciones vigentes se incluye el contenido validado de `train`/`dev` o entrenamiento. Un `eval_case` o `eval_rubric` vinculado a un split `test` congelado se deniega siempre en la CLI de revisión, incluso con `--purpose evaluation`, sin consumir `open_test_once`; el único acceso a test es el gate explícito existente del protocolo de evaluación. Cuando el objetivo de evaluación/entrenamiento está oculto, `list` y `detail` redactan por defecto `task.reason`, `task.options`, textos libres de `events` y `evidence.spans[].excerpt` (y metadatos de fuente/span asociados), además de no exponer aportaciones, casos ni diferencias. La prueba/entrenamiento no se revela por el mero hecho de tener un rol local.
- **Inquietudes activas**: el detalle de una tarea `active_inquiry` muestra la pregunta, opciones y metadatos de respuestas/declaraciones visibles, sin convertir respuestas en votos ni en aprobación.

## Diagnóstico de vigencia, CAS y cancelación

`review detail` y `review list` evalúan la frescura con las mismas reglas de dominio que usan las mutaciones: política congelada, digest del objetivo, revisión histórica, evidencia/fuentes, consentimiento/visibilidad, separación de autoría y estado reclamado. Los diagnósticos tipados (`POLICY_CHANGED`, `TARGET_HISTORICAL`, `TARGET_CHANGED`, `SOURCES_UNAUTHORIZED`, `CONSENT_OR_VISIBILITY`, `ACTOR_IS_KNOWN_AUTHOR`, etc.) indican qué cambió sin sobrescribir la tarea.

Los errores de los comandos de revisión se emiten como JSON legible en stderr con código, mensaje, acción, estado/asignación de tarea, revisión esperada/actual, explicación y objeto `reopen` con una indicación explícita. Un CAS obsoleto (`expected revision ...`) no modifica nada y recomienda reintentar con la revisión actual; una tarea histórica recomienda crear una tarea nueva con `review reopen` (y `--target-id` si hay sucesor) sin tocar la anterior; una tarea ya decidida no se sobrescribe. La cancelación de una ronda CAI-16 deja las tareas en `cancelled`, emite un evento de cancelación y no crea decisiones; los intentos posteriores de reclamar/decidir fallan de forma explicable y tampoco emiten decisión. Cancelar el recorrido guiado o responder negativamente a la confirmación no escribe ninguna transición ni decisión.

## Límites y separación de autoridad

- Esta capa no crea una segunda autoridad, no cambia la política ejecutable, no añade votos, quórum, delegación ni consenso automático, y no convierte análisis, testigos, objeciones o disenso en decisiones.
- La ratificación CAI-12 sigue siendo un flujo separado y explícito; ninguna vista o sugerencia de revisión crea una release ni autoridad normativa.
- No hay autenticación ni ACL de red; SQLite y los textos se almacenan sin cifrado y quedan bajo control del operador local.
- La consulta es de solo lectura y no añade migraciones ni dependencias globales. Los datos ocultos se presentan con metadatos mínimos; la protección real del archivo SQLite depende del control del proceso y del sistema operativo.
- El recorrido guiado es local y opt-in; no hay web ni multiusuario en CAI-25. CAI-26 abordará la web local y la colaboración multiusuario sigue fuera de alcance.

## Verificación

Las pruebas enfocadas nuevas están en `tests/constitution/test_review_ux.py` (14 pruebas de servicio y CLI): listado/detalle con contexto, aportaciones privadas y consentimiento retirado, objeciones y disenso, conflicto/testigos/diferencias, tarea histórica, CAS y reapertura sin sobrescritura, guiado/cancelación sin decisión, permisos y separación de autoría, contenido de evaluación/entrenamiento oculto por defecto y visible solo con finalidad/permiso, denegación de test congelado para caso y rúbrica sin consumir `open_test_once`, redacción de motivo/opciones/eventos/evidencia con centinelas, visibilidad explícita de train/dev autorizados, y ronda activa cancelada sin decisión.

Verificación: la suite offline completa previa a la corrección de revisión pasó 434 pruebas OK en 1560.610 s; tras corregir el gate de test y la redacción de campos ocultos, el bloque enfocado de gobernanza/conflictos/aprendizaje activo/revisión pasó 64 pruebas OK en 140.549 s (incluidas las 14 de `test_review_ux.py`) con Python 3.13 y `ResourceWarning` como error. `compileall -q mason tests`, `uv lock --check --offline` y `git diff --check` correctos. El detalle queda en `docs/constitution/implementation-status.md` y en el plan CAI-25.
