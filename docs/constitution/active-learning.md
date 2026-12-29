# Aprendizaje activo local

CAI-16 prepara preguntas para la cola de revisión existente. No decide la validez de un criterio ni modifica autoridad o releases. Los identificadores de actor son locales y no constituyen autenticación; SQLite no está cifrado.

## Pool y señales

`active_learning.pool.create_pool` congela preguntas de candidatos, conflictos, sugerencias de vacío y pares de preferencias. Los objetivos y la evidencia se verifican por digest y permiso; candidatos ICAI/GCAI requieren referencias train compartibles y consentimiento vigente. Para preferencias se leen solo las vistas `train` y `dev`; el test independiente no entra en el pool ni en la selección. Las anotaciones privadas no son elegibles para la cola compartida. Cambios de consentimiento, correcciones, fuentes o evidencia vuelven históricas las preguntas dependientes.

Las preguntas son plantillas genéricas: el pool no copia respuestas, razones ni texto de fuentes. Ámbitos, familias y participantes de preferencias se representan por hashes estables. Estos hashes son seudónimos, no cifrado: valores fáciles de adivinar pueden recuperarse mediante comparación. Las señales incluyen severidad declarada, dudas, evaluaciones de evidencia vigentes, cobertura de vacíos, desacuerdo y abstención observados. Una señal no disponible queda `None`; no se inventa un resultado de juez o modelo.

## Rondas y cola

`SelectionPolicy` fija presupuesto de preguntas, cuota de control aleatorio, límites por familia, tipo, ámbito y participantes conocidos, y máximo de rondas. `freeze_round` reserva primero el control con seed y luego prioriza por severidad y señales verificadas, con desempate estable. Los límites también se aplican al control. Los conflictos críticos tienen la mayor prioridad en el brazo priorizado, aunque un presupuesto agotado o una cuota dura puede impedir su selección; esto no implica que otros casos carezcan de importancia. El manifiesto conserva elegidos, componentes, excluidos y motivo de parada. No reordena una ronda después de recibir respuestas.

`queue_round` crea tareas `active_inquiry` en CAI-10 de forma reanudable, con IDs deterministas y verificaciones CAS. La política de gobernanza debe permitir `answer_inquiry` sobre `active_inquiry` al rol revisor. La separación de autor también excluye a participantes identificados de revisar su propia pregunta. Una cancelación explícita detiene tareas abiertas de la ronda y deja un evento; no revierte decisiones.

Una pregunta diferida no se reencola con la misma evidencia. Una anotación nueva o evaluación de evidencia vigente puede justificar otra pregunta enlazada; un cambio de estado por sí solo no basta. `authorize_revisit` permite a un mantenedor autorizar explícitamente la reconsideración, con razón y referencia al diferimiento. La autorización se consume al seleccionar.

`respond` cierra una tarea reclamada solo con una anotación nueva vinculada al par, una declaración o caso existente válido, o una negativa explícita. La anotación y el cierre son atómicos; `tie`, `abstain` y `both_bad` se conservan sin transformarlos en votos binarios. La nueva anotación puede volver histórico el dataset congelado de CAI-13, por lo que otras tareas que dependan de él deberán regenerarse con un manifiesto vigente. Ninguna respuesta equivale a aprobar una norma.

## Resultados y deliberación

`record_outcome` registra una valoración humana explícita y `report_round` muestra, por brazo, cantidades seleccionadas, respuestas, negativas, resultados revisados, esfuerzo conocido y denominadores. Un resultado sin revisión o esfuerzo no registrado permanece desconocido. El reporte indica si el presupuesto declarado y los tamaños realmente seleccionados son iguales; con brazos desiguales no debe interpretarse como comparación bajo igual presupuesto. Las respuestas revocadas o no visibles se excluyen del reporte. El análisis es exploratorio y las muestras pequeñas no prueban representatividad ni causalidad.

`deliberate_preferences` está desactivado por defecto. Al habilitarse para un par `train`/`dev`, distingue origen humano, IA y fixture, preserva abstenciones y puede mostrar razones y declaraciones vinculadas solo al actor autorizado cuando se solicitan detalles. Las objeciones se conservan; no hay recuento de rasgos sensibles ni inferencia de consenso poblacional. El código no realiza reformulaciones editoriales automáticas. La lectura directa de test por otros servicios locales sigue siendo posible para actores autorizados; CAI-16 no puede detectar conocimiento humano previo.

CAI-25 muestra en `mason constitution review detail` los metadatos de una tarea `active_inquiry`, la pregunta/opciones y las respuestas/declaraciones visibles según la misma frontera de permisos; no presenta votos, quórum ni consenso y no transforma respuestas en aprobación. Cancelar una ronda deja las tareas `cancelled` sin emitir decisión, y la CLI explica ese estado al intentar continuar. Ver [revisión local y disenso en la CLI](ux.md).
