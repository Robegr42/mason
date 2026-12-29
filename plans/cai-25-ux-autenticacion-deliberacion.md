# CAI-25 — Revisión y disenso local en la CLI

**Estado:** implementado el 2026-12-29 (cambios en el worktree para revisión; sin commit ni push). **Interfaz elegida:** CLI existente. **Primer flujo:** cola de revisión y conflictos. **Visibilidad:** permisos actuales; aportaciones privadas y datos de test/entrenamiento ocultos por defecto. **Deliberación:** razones, objeciones y disenso sin votos. **Multiusuario:** diferido. La web local se planifica como tarea posterior en [CAI-26](cai-26-web-local-paridad-funcional.md).

**Fuentes:** `MASON_CONSTITUTIONAL_AI_SPEC.md` §8 y §17, `docs/constitution/governance.md`, `docs/constitution/active-learning.md` y las decisiones explícitas del mantenedor. **Dependencias funcionales:** CAI-10/16 para tareas y deliberación; CAI-12 para ratificación; CAI-20 para reportes cuando se muestren. CAI-23/24 ofrecen objetivos adicionales de revisión, pero no cambian la autoridad de este lote.

## Punto de partida y objetivo

`mason constitution review` ya expone `list`, `detail`, `claim`, `defer`, `resume` y `decide` sobre la política local y SQLite/CAS. Otros comandos muestran informes, diferencias y ratificación. El operador elige un ID de actor; ese ID no autentica a una persona. No hay servidor web, sesiones ni votación. CAI-25 mejora el recorrido local de revisión y resolución de conflictos utilizando esos servicios, sin duplicar el harness ni cambiar por presentación los schemas normativos.

El resultado debe permitir entender una tarea, su evidencia, alternativas, vigencia y consecuencias antes de decidir; pausar y reanudar; registrar justificaciones y disenso existente; y ver claramente un conflicto de revisión obsoleta. Ninguna decisión de aprobación, autoridad o ratificación se preselecciona ni se infiere del silencio.

## Contrato de implementación

1. Inspeccionar las rutas reales de `governance/cli.py`, cola CAI-10, conflictos CAI-09 y deliberación CAI-16. Mantener los comandos y argumentos no interactivos existentes; cualquier recorrido guiado es opt-in y usa las mismas operaciones de aplicación.
2. Mejorar lista y detalle para mostrar estado, prioridad, objetivo/digest, política vigente, autoría disponible, motivo, fuentes/spans autorizados, opciones, conflictos/testigos y diferencias cuando el servicio pueda obtenerlos. Mostrar incertidumbre o datos faltantes en lugar de inventar evidencia.
3. Guiar `claim`, `defer`, `resume` y `decide` con actor, acción, evento, razón y revisión esperada explícitos. Una tarea histórica o un CAS fallido debe explicar qué cambió y cómo reabrirla; nunca sobrescribir el trabajo anterior. Una cancelación no emite decisión.
4. Mostrar razones, objeciones y disenso a través de `StatementInput`, `CaseDecision`, decisiones de revisión y servicios existentes según visibilidad. Si falta una operación de consulta necesaria, añadirla en el servicio autorizado antes de exponerla en CLI. No añadir votos, quorum, delegación ni consenso automático.
5. Conservar la visibilidad actual: contenido `private` solo para su autor por la API, `project` sujeto a consentimiento, y datos de test/entrenamiento solo con permiso y finalidad explícitos. La CLI no lee tablas SQLite directamente para saltarse las comprobaciones del dominio. Mostrar metadatos mínimos cuando el texto no sea visible.
6. La ratificación CAI-12 permanece separada y explícita. Una revisión, objeción o propuesta automática no crea por sí sola una release ni autoridad normativa. No añadir autenticación, servidor web o dependencia UI global en este lote.

## Archivos orientativos

- `mason/constitution/governance/cli.py`: recorrido local, presentación y diagnósticos; reutilizar comandos existentes.
- Servicios de `governance/`, `conflicts/` y, si hace falta, `active_learning/`: consultas tipadas con permisos, vigencia y CAS. Mantener importación ligera.
- `tests/constitution/`: pruebas de recorrido CLI y límites de autorización, privacidad, cancelación y concurrencia con fixtures sintéticos.
- `docs/constitution/ux.md`, `docs/constitution/implementation-status.md`, `AGENTS.md`: contrato final, límites y verificación; actualizar este plan con la entrega.

## Secuencia y aceptación

1. Inventariar el recorrido actual y fijar ejemplos sintéticos de tarea vigente, obsoleta, diferida y conflicto con objeción.
2. Implementar consultas y presentación sin alterar las reglas de autoridad; después, el recorrido guiado opt-in si mejora el flujo seleccionado.
3. Verificar que un operador puede listar, inspeccionar, reclamar, diferir/reanudar y decidir con justificación; que se ve el disenso permitido; y que cancelar, carecer de permiso o encontrar CAS obsoleto no emite decisión.
4. Comprobar que la salida no revela aportaciones privadas ni test/entrenamiento sin permiso, que la CLI funciona con teclado y errores legibles, y que los comandos actuales siguen funcionando.
5. Ejecutar pruebas enfocadas y suite offline con Python 3.13 y `ResourceWarning` como error, `compileall`, `uv lock --check --offline` y `git diff --check`. Documentar límites reales.

**Criterio de terminado:** el flujo local de revisión/conflictos es utilizable y reanudable desde la CLI, con permisos y CAS existentes, disenso visible solo cuando está autorizado y sin decisiones automáticas. CAI-26 aborda la web local por separado; colaboración multiusuario sigue pendiente de una instrucción expresa.


## Entrega implementada

- **Servicio de consulta y diagnósticos:** `mason/constitution/governance/query.py` (`review_task_listing`, `review_task_detail`, `task_diagnostics`, `explain_review_error`). Mantiene importación ligera, solo lee y no altera autoridad/CAS. Reutiliza las comprobaciones de dominio de gobernanza, conflictos y aprendizaje activo; la CLI no lee SQLite directamente.
- **CLI existente:** `mason/constitution/governance/cli.py` conserva `list`, `detail`, `claim`, `defer`, `resume` y `decide` con sus argumentos. `list`/`detail` muestran estado, prioridad, objetivo/digest, política, autoría, motivo, evidencia/span autorizados, opciones, conflictos/testigos, aportaciones/versiones con objeciones, casos/disenso, decisiones, eventos y diferencias cuando existen. `detail --purpose` revela contenido de evaluación/entrenamiento solo con finalidad, permiso y validación vigentes; por defecto muestra metadatos mínimos. Las aportaciones privadas o sin consentimiento solo muestran metadatos mínimos al actor no autor; su autor sigue viendo su contenido. Los errores de dominio salen como JSON legible con explicación, revisión actual y guía de reapertura; un CAS fallido no escribe y una tarea histórica/decidida no se sobrescribe.
- **Reapertura y recorrido guiado:** `review reopen` crea una tarea nueva con `queue_review`/CAS sobre el objetivo vigente (`--target-id` para un sucesor histórico) sin tocar la anterior. `review guide` es opt-in, pide acción/evento/razón/decisión/revisión esperada explícitos, no preselecciona ninguna decisión y confirma con valor negativo por defecto; cancelar/rechazar/abortar no escribe ni emite decisión. Usa las mismas operaciones de aplicación (`transition_review_task`, `submit_review`, `queue_review`).
- **Disenso y límites:** razones, objeciones, casos y decisiones se muestran según visibilidad; no hay votos, quórum, delegación ni consenso automático. Las tareas `active_inquiry` muestran metadatos/respuestas/declaraciones visibles sin votos; una ronda cancelada no emite decisión y la CLI lo explica. La ratificación CAI-12 y la autoridad humana siguen separadas. Sin web, autenticación, multiusuario, cambios de esquema/migraciones ni dependencias globales.
- **Pruebas:** `tests/constitution/test_review_ux.py` con 14 pruebas enfocadas (servicio y CLI) sobre listado/detalle, privacidad y consentimiento retirado, objeciones/disenso, conflictos/testigos/diferencias, tareas históricas, CAS y reapertura, guiado/cancelación, permisos/separación de autoría, contenido de test/entrenamiento oculto y explícito, denegación de test congelado sin consumir `open_test_once`, redacción de campos ocultos con centinelas y ronda activa cancelada.
- **Documentación:** `docs/constitution/ux.md` (nuevo), `docs/constitution/governance.md`, `docs/constitution/active-learning.md`, `docs/constitution/implementation-status.md` y `AGENTS.md`.
- **Verificación:** suite offline completa previa a la corrección de revisión: 434 pruebas OK en 1560.610 s con Python 3.13 y `ResourceWarning` como error; tras corregir el gate de test congelado y la redacción de campos ocultos, bloque enfocado de gobernanza/conflictos/aprendizaje activo/revisión: 64 pruebas OK en 140.549 s (incluidas las 14 de `tests/constitution/test_review_ux.py`); `compileall -q mason tests`, `uv lock --check --offline` y `git diff --check` correctos. Evidencia ampliada en `docs/constitution/implementation-status.md`.
- **Decisiones abiertas:** interfaz web local y paridad funcional en CAI-26; autenticación multiusuario/ACL de red, votos/consenso formal y publicación pública siguen fuera de alcance. El operador local sigue siendo la frontera de confianza y SQLite no está cifrado.

## Corrección tras revisión

- **Gate de test:** `_visible_target_content` comprueba si un `eval_case` o `eval_rubric` está vinculado en algún `eval_dataset` congelado a un split `test`; en ese caso deniega contenido con `split_test_requires_open_test_once` y `test_gate_consumed: false`, incluso con `--purpose evaluation` y actor autorizado. No llama a `open_test_once` ni consume la apertura; `train`/`dev` conservan la visibilidad explícita cuando permiso y validación son vigentes.
- **Redacción de objetivos ocultos:** `review list` y `review detail` redactan por defecto `task.reason`, `task.options`, textos libres de `events` (se conservan solo metadatos seguros) y `evidence.spans`/metadatos de fuente y extracto cuando el target eval/entrenamiento no es visible; también omiten aportaciones/casos/diferencias. Con contenido explícitamente visible (train/dev/entrenamiento autorizado) se conserva el contrato de campos histórico.
- **Regresiones:** la prueba nueva usa un dataset congelado con split `test`, actor autorizado y `--purpose evaluation`, verifica que `evaluation_test_openings` permanece en cero, cubre también `eval_rubric` y comprueba centinelas en razón/opciones/evento/evidencia para caso test oculto y para entrenamiento oculto, además de la visibilidad explícita de un caso `train`.
