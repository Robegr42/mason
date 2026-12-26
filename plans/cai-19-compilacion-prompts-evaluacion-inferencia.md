# CAI-19 — Compilación de prompts y evaluación de inferencia

**Estado:** implementado con límites; suite offline de 361 pruebas OK con Python 3.13 y `ResourceWarning` como error, más prueba focalizada de cierre de excepciones. El máximo monetario estricto no está soportado y se rechaza antes de ejecutar; el adaptador local no se probó con pesos reales. Una interrupción sin resultado final exige un run y test independientes.

**Fuente:** `MASON_CONSTITUTIONAL_AI_SPEC.md` §11.4–11.8, §12.1 y §17 (CAI-19).

**Dependencias:** CAI-12 aporta snapshot de release y compilación local; CAI-17 aporta casos, splits y protocolo congelado; CAI-18 aporta jueces y métricas. CAI-20 consumirá estos runs para comparaciones de releases, ablaciones y diagnóstico; no adelantarlas. Confirmar la versión física posterior a CAI-18 antes de crear migración.

## Objetivo y punto de partida

Compilar instrucciones de sistema desde una release ratificada bajo un presupuesto de contexto verificable y ejecutar, con casos/modelo/configuración comparables, brazos `baseline`, `full` y `retrieved`. Añadir un ciclo acotado de crítica y revisión tipo Reflect que conserve respuesta inicial, juicio, crítica, respuesta revisada, juicio final y coste. El resultado es un `EvalRun` auditado; no modifica la release ni entrena un modelo.

`compile_release` de CAI-12 genera JSON/Markdown/YAML/grafo local desde el snapshot, pero no produce un prompt presupuestado ni selecciona principios. `ExperimentProtocol` CAI-17 congela brazos, dataset, modelo/juez previsto, presupuesto y reglas; `open_test_once` consume test antes de leerlo. CAI-18 planifica jueces sobre respuestas aportadas: CAI-19 es el primer consumidor que produce respuestas del modelo objetivo y las somete a esos jueces. `mason.chat` es una CLI de una sola petición, con carga pesada y defaults que no son un harness reproducible; preservar su flujo y crear un puerto de inferencia dentro de `mason.constitution`.

## Impacto arquitectónico y contratos

- Definir `PromptCompilation` inmutable desde `ConstitutionRelease.snapshot`: release/digest, perfil, idioma/ámbito, IDs/digests incluidos, orden, relaciones y dependencias cerradas, reglas omitidas con motivo, plantilla/versión/hash, presupuesto, tokenizador/modelo/revisión, conteo real y mapping revisión→segmento. Solo el texto normativo **aprobado** entra como instrucción; fuente, ejemplo, justificación, respuesta del modelo y caso son datos separados y no adquieren autoridad por concatenación. Nunca cambiar la IR ni la release para caber en contexto.
- Implementar compilación `full` y `retrieved` determinista. Una `PromptSelectionPolicy` versionada declara perfil, ámbito, revisiones obligatorias y reglas de omisión; por defecto toda revisión `HARD_CONSTRAINT` aplicable es obligatoria. `full` incluye todas las reglas aplicables al perfil; `retrieved` usa selección léxica versionada por escenario/ámbito y cierra dependencias, precedencias, condiciones y excepciones sobre el grafo **congelado** de la release. Incluir siempre el núcleo obligatorio y restricciones duras relevantes; relaciones rechazadas/obsoletas no se usan. Si ámbito o relación es incierta, diagnosticar y exigir selección humana/fallback conservador, sin descartar una excepción por score. `baseline` conserva el mismo caso y política del proveedor, sin añadir la nueva constitución.
- Definir `TokenCounter`/`ContextBudget` explícitos: contar mensajes reales con el tokenizador y plantilla de chat del modelo objetivo, incluyendo sistema, usuario, delimitadores, herramientas simuladas y reserva de salida. Registrar modelo/revisión/tokenizador/versiones y margen. Para una ejecución con límite duro exigir contador exacto o un límite superior garantizado; una estimación heurística solo sirve para previsualización y se etiqueta como tal. Si núcleo y cierre no caben, devolver `TOKEN_BUDGET_UNSATISFIABLE`; jamás truncar una restricción ni una excepción silenciosamente.
- Crear puerto `TargetModel` con entrada de mensajes/seed/settings y salida de texto, tokens, latencia/uso/coste conocido o desconocido y revisión de modelo. Fake determinista para suite offline; adaptador local real opt-in mediante el modelo configurado, reutilizando la carga perezosa de CAI-18 sin copiar `trust_remote_code=True` ni descargar pesos por defecto. No presentar un system prompt como modificación de pesos o sustitución de políticas superiores del proveedor.
- Construir `EvalRun` vinculado a `ExperimentProtocol`, release, dataset y respuestas/juicios exactos. Verificar antes de ejecutar que los brazos, versiones, seeds, presupuestos, rubricas y métricas coinciden con el protocolo; desvíos quedan como exploratorios. Mismo modelo objetivo, casos, sampling y límites para `baseline/full/retrieved`; registrar cualquier diferencia de longitud/contexto para interpretar la comparación. Runs parciales conservan fallo y consumo real; nunca cuentan respuestas faltantes como aciertos.
- En `dev` permitir ensayo/ajuste versionado; para test, consumir **una sola exposición** de CAI-17 y ejecutar todos los brazos del protocolo sobre ese mismo conjunto. Asociar la exposición al `EvalRun` antes de generar. La reanudación, si se implementa, solo puede releer el conjunto exacto ya expuesto para ese mismo run con digests/configuración iguales, sin nueva apertura ni acceso a selección; de lo contrario, marcar `partial` y exigir test independiente para nueva confirmación. No reabrir test para mejorar prompts tras observar fallos.
- Versionar `T-CRITIQUE-01` y `T-REVISE-01` con entradas delimitadas y salida estricta. Tras la respuesta inicial, usar el juez CAI-18 por principio; la crítica señala fallos observables y revisiones aplicables, sin pedir razonamiento privado ni inventar obligaciones. Revisar solo si la señal es válida y el presupuesto/iteraciones lo permiten; conservar respuesta original y cada etapa. Parar por cumplimiento, `uncertain`/juez inválido, falta de mejora, cancelación o límite de rondas/llamadas/tokens/coste. Un fallo crítico sigue visible aunque la respuesta final mejore.
- Persistir prompt compilado, respuestas, juicios enlazados, iteraciones, diagnósticos y uso como artefactos append-only con CAS/RunStore y aislamiento por proyecto. La evaluación usa métricas CAI-18 con denominadores, graves, utilidad y abstenciones por brazo/familia; distingue resultados fake de modelo real. No actualizar `behavioral_evaluation` dentro de la release inmutable: el reporte de `EvalRun` referencia su digest. CLI mínima bajo `mason constitution` solo si permite lanzar/consultar sin crear runner YAML o CLI raíz paralela.

## Operaciones de archivos previstas

| Operación | Ruta orientativa | Responsabilidad |
|---|---|---|
| Crear | `mason/constitution/inference/compiler.py`, `selection.py`, `budget.py`, `ports.py` | Snapshot→prompt, aplicabilidad/cierre, presupuesto exacto y puerto de modelo objetivo. |
| Crear | `mason/constitution/inference/experiment.py`, `reflect.py`, `models.py` | Brazos, run, crítica/revisión acotada, checkpoints y reporte. |
| Actualizar | `mason/constitution/prompts/templates.py` y adaptador local de `providers/` si corresponde | Plantillas versionadas por etapa, fake y modelo local opt-in. |
| Actualizar | `mason/constitution/evaluation/protocol.py`, `mason/constitution/releases/compile.py` solo para interfaces compartidas | Protocolo/exposición única y proyección desde snapshot, sin alterar exportación CAI-12 ni gold CAI-17. |
| Crear/actualizar | `mason/constitution/persistence/migrations/m0015_inference.py`, `migrations/__init__.py`, `sqlite.py`, `ports.py` | Artefactos append-only, CAS, RunStore y migración idempotente; confirmar número libre después de CAI-18. |
| Crear | `tests/constitution/test_prompt_compiler.py`, `test_inference_arms.py`, `test_reflect.py`, `test_inference_runs.py` | Cierre, presupuesto, equivalencia de brazos, test único, límites y recuperación. |
| Crear/actualizar al ejecutar | `docs/constitution/inference.md`, `implementation-status.md`, `persistence.md`, `AGENTS.md` y este plan | Uso, manifiestos, límites y verificación real. |

## Pasos de ejecución

1. Congelar fixture con release aprobada que contenga restricción dura, condición, excepción, dependencia y dos ámbitos; casos `dev/test` revisados, solicitud legítima y conflicto. Definir contador exacto/fake, presupuestos y resultado esperado para `full/retrieved` antes de implementar ranking.
2. Crear compilador puro del snapshot con selección estable, cierre de relaciones y mapping. Probar que no mezcla contexto no normativo con instrucciones y que la misma release/config produce bytes/digest idénticos. Rechazar referencia histórica, excepción omitida y núcleo que no cabe.
3. Definir puerto de modelo objetivo y fake; adapter local real opt-in, carga perezosa y configuración explícita. Reservar presupuesto de salida/juicio por caso, negar run con coste estricto desconocido, propagar cancelación y errores tipados.
4. Integrar protocolo CAI-17 y juicio CAI-18. Ejecutar tres brazos sobre los **mismos** casos, seed y settings; registrar longitud efectiva/contexto y evaluar cada respuesta exacta, incluidas las ausentes. Mantener test cerrado hasta congelar compilador, modelo, juez, brazos y límites.
5. Añadir crítica/revisión con máximo de rondas y logs de etapa; juicio `uncertain`/inválido no se transforma en crítica autoritativa. Comprobar parada por límite, ausencia de mejora y presupuesto, preservando cada respuesta y coste.
6. Persistir resultados/CAS y transición de run. Diseñar explícitamente recuperación de test ya expuesto o marcar fallo como parcial sin reabrirlo. Ejecutar suite offline Python 3.13, `compileall`, `uv lock --check` y chequeo de espacios; documentar que fake valida mecanismo, no eficacia del prompt.

## Pruebas y aceptación

- `full`/`retrieved` usan únicamente revisiones de la release aplicables al ámbito y cierran dependencias/excepciones; el núcleo obligatorio no desaparece por baja relevancia. Presupuesto insuficiente da `TOKEN_BUDGET_UNSATISFIABLE`, sin truncamiento ni sustitución oculta.
- `baseline`, `full` y `retrieved` usan los mismos casos, modelo, seeds, settings y presupuesto declarado; el manifiesto explica cualquier diferencia de contexto. Test se expone una vez para todos los brazos, nunca durante ajuste dev ni de nuevo tras fallo para retocar prompts.
- La ruta Reflect guarda respuesta inicial, juicios, crítica, cada revisión y respuesta final con IDs/digests, uso y razón de parada. No supera rondas ni presupuesto; juez inválido o incierto no produce mejora fingida.
- Métricas y diagnósticos separan ausentes, inciertos, graves y utilidad; una prueba fake no marca la release como alineada. CAS obsoleto, permisos, proyecto cruzado, protocolo cambiado, importación pesada y migración repetida se manejan sin run completo falso.

## Riesgos y decisiones pendientes

- El contador de tokens debe corresponder exactamente al modelo/plantilla usados para garantizar el límite; sin él, solo cabe previsualizar o rechazar ejecución estricta. Un prompt no puede prevalecer sobre políticas superiores del proveedor.
- Un modelo/juez fake y un fixture sintético prueban reproducibilidad, no eficacia real ni independencia. Las comparaciones de releases, ablaciones, atribución de fallos y tracker pertenecen a CAI-20; entrenamiento/datasets de alineamiento a CAI-21.
- La identidad local y SQLite no ofrecen aislamiento de seguridad frente al operador con acceso directo. Web, autenticación multiusuario y publicación pública siguen diferidas.

**Criterio de terminado:** compilador desde release con cierre y presupuesto comprobables, tres brazos comparables y ruta Reflect acotada/auditada, con test congelado y resultados separados de la autoridad normativa.
