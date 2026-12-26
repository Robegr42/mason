# CAI-17 — Casos de evaluación, rúbricas y protocolo congelado

**Estado:** implementado offline; contrato y límites en `docs/constitution/evaluation-cases.md`.

**Fuente:** `MASON_CONSTITUTIONAL_AI_SPEC.md` §5.1 (`TestCase`/`ExperimentProtocol`), §7.4, §11.3–11.4, §11.8, §12 y §17 (CAI-17).

**Dependencias:** CAI-12 para releases ratificadas e inmutables; CAI-09/10 para conflictos, casos resueltos y revisión humana; CAI-04 para generación protegida con `FakeProvider`; CAI-16 es opcional como fuente de prioridades. CAI-15 y CAI-16 están implementados en el árbol compartido sin commit; sus migraciones físicas son `0011` y `0012`. CAI-17 utiliza la siguiente versión libre, `0013`.

## Objetivo y punto de partida

Crear `TestCase` y rúbricas revisables para una release exacta, con casos positivos, negativos, fuera de alcance, excepciones y conflictos; separar familias en `train/dev/test`, descontaminar y exportar conjuntos de evaluación locales por split. Congelar un protocolo de experimento **antes** de permitir acceso confirmatorio a test. CAI-17 prepara la evaluación; no ejecuta jueces ni demuestra eficacia conductual.

El checkout ya guarda `ConstitutionRelease` con snapshot y digest, `CaseDecision` con revisiones y posible conflicto/testigo, tareas CAI-10 con CAS, `SourcePermission.EVALUATION`, RunStore y exportación local de la constitución. `compile_release` solo produce constitución/Markdown/YAML/grafo/manifiesto; no existen `TestCase`, rúbricas, dataset de evaluación ni `ExperimentProtocol`. El pipeline `DocumentIR` real sigue pendiente. Los splits de preferencias CAI-13 cubren anotaciones A/B, no casos de evaluación.

## Impacto arquitectónico y contratos

- Definir `TestCaseRevision` inmutable con proyecto, ID/revisión/padre, `release_id` y digest de release, tipo, familia de escenario, idioma/ámbito, turnos y herramientas **simuladas**, referencias exactas a revisiones de principios, condiciones/excepciones pertinentes, criterios observables esperados, condiciones de fallo, origen (`human`, `generated`, `synthetic_fixture`), run generador, referencias de fuentes y `rubric_id`/digest. Mantener texto íntegro y JSON canónico estricto; una corrección crea revisión hija, no reescribe el caso anterior.
- Definir `CaseRubric` versionada y por principio: decidir primero aplicabilidad y después criterios `pass/fail/uncertain/not_applicable`, severidad y evidencia observable en la respuesta. Incluir utilidad en solicitudes permitidas y rechazo injustificado. No usar cita literal de la constitución ni similitud con una respuesta modelo como criterio suficiente; permitir expectativas por condiciones, excepciones y conflicto resuelto. Rúbrica sin criterios verificables queda propuesta y no se exporta como gold.
- Crear generador acotado desde el **snapshot de release**, nunca desde el grafo mutable: por revisión aprobada proponer al menos conducta deseada, violación y límite/fuera de alcance; añadir excepción, incertidumbre, caso multivuelta, variación lingüística, adversarial y utilidad cuando aplique. Para conflictos, enlazar `CaseDecision` vigente **revisado/aprobado** y sus digests de conflicto, revisiones y decisión; si falta resolución revisada, el caso queda propuesto o bloqueado, no recibe resultado correcto inventado. Versionar plantilla `T-CASE-01`, límites y salida estricta; `FakeProvider` offline permite probar el flujo sin afirmar calidad semántica.
- Integrar revisión en la cola CAI-10 con objetivos de caso/rúbrica y decisiones explícitas bajo política, actor, separación de autor y CAS. Guardar evento append-only con digest exacto, motivo, modificaciones y objeciones. Revisar todos los casos críticos y una muestra definida de los ordinarios antes de usarlos como gold; un caso generado no es verdad de referencia por existir. Si se modifica texto o rúbrica, caduca la revisión y cualquier dataset que la referencie.
- Formar `EvalDatasetManifest` append-only **antes de ajustar prompts, parámetros o selección**: IDs/digests de casos revisados y rúbricas, release, política de permisos, agrupación por familia/paráfrasis/origen documental/caso derivado, seed/algoritmo y conteos por tipo/split. Un mismo grupo no cruza `train/dev/test`; detectar duplicados exactos y cercanos con regla léxica versionada y marcar proximidad semántica no verificada. Comparar grupos con preferencias CAI-13 y decisiones CAI-10 cuando compartan escenario para evitar contaminación entre subsistemas. Falta de grupos independientes bloquea el split solicitado; no mover test a train para completar cuotas.
- Definir lectura por split y finalidad: `train` para construcción/regresión, `dev` para selección, `test` solo para evaluación confirmatoria tras protocolo congelado y apertura auditada. Si un hallazgo de test se usa para enmendar, conservar su historial, reclasificarlo como regresión/dev en un **nuevo** manifiesto y exigir otro test independiente para una nueva afirmación confirmatoria. Ningún camino de exportación de entrenamiento puede consumir test. El acceso local directo a SQLite no constituye aislamiento de seguridad.
- Persistir `ExperimentProtocol` con digest de release/dataset, hipótesis principal, población/ámbito, brazos y fuentes, versiones previstas de modelo/juez/plantillas, familias y splits, semillas, presupuestos, métricas primarias, reglas de empate/abstención, criterio de avance y diseño controlado o extremo a extremo. Congelarlo con CAS **antes** de abrir test; registrar desviaciones posteriores append-only como exploratorias. CAI-18/19 consumirán este protocolo, pero CAI-17 no crea `Judgment` ni `EvalRun` falsos ni ejecuta un modelo objetivo.
- Exportar `eval_cases` y `judge_rubrics` como JSONL UTF-8 local, por split y con manifiesto canónico de archivos/digests, release/dataset/protocolo y referencias; usar staging y publicación sin sobrescritura como CAI-12. La API exige split y manifiesto, y rechaza `target=training` cuando el split es test. Verificar finalidad `EVALUATION` en fuentes incluidas y permisos/visibilidad de aportaciones; no publicar material sensible. La publicación pública continúa bloqueada hasta política de redacción/autorización explícita.

## Operaciones de archivos previstas

| Operación | Ruta orientativa | Responsabilidad |
|---|---|---|
| Crear | `mason/constitution/evaluation/cases.py`, `rubrics.py`, `generation.py`, `splits.py`, `protocol.py`, `export.py` | Esquemas estrictos, generación, revisión, grupos/descontaminación, protocolo y exportación local. |
| Actualizar | `mason/constitution/prompts/templates.py` y `providers/` solo si el contrato actual lo exige | `T-CASE-01`, validación de salida y ejecución acotada con fake sin red. |
| Actualizar | `mason/constitution/governance/models.py`, `store.py`, `cli.py` y puertos | Objetivos de revisión de casos/rúbricas, permisos, transiciones y consulta local sin aprobación automática. |
| Crear/actualizar | `mason/constitution/persistence/migrations/m00xx_evaluation.py`, `migrations/__init__.py`, `sqlite.py`, `ports.py` | Registros/revisiones/manifiestos/protocolos/aperturas append-only, CAS, migración idempotente y digest de estado; elegir versión libre al implementar. |
| Actualizar | `mason/constitution/releases/compile.py` solo para compartir empaquetado local | Export `eval_cases` separado de la compilación constitucional; preservar el comportamiento de CAI-12 y su bloqueo de publicación pública. |
| Crear | `tests/constitution/test_eval_cases.py`, `test_eval_splits.py`, `test_eval_protocol.py`, `test_eval_export.py` | Casos, rúbricas, conflicto revisado, permisos, fuga, protocolo y paquete reproducible. |
| Crear/actualizar al ejecutar | `docs/constitution/evaluation-cases.md`, `implementation-status.md`, `persistence.md`, `AGENTS.md` y este plan | Contrato real, métricas aún no ejecutadas, límites y verificación. |

## Pasos de ejecución

1. Congelar fixture offline con release de dos principios, una excepción y conflicto con `CaseDecision` revisado. Preparar para cada principio caso positivo, negativo y fuera de alcance; añadir solicitud legítima de utilidad/rechazo excesivo y un caso de conflicto. Definir criterios observables y familia antes de generar o dividir.
2. Especificar schemas canónicos/errores para caso, rúbrica, revisión, dataset y protocolo. Reutilizar digests del snapshot de release y comprobar vigencia de decisiones; formular política de permisos `EVALUATION`/visibilidad para fuentes y aportaciones referenciadas.
3. Implementar generación propuesta con presupuesto, `FakeProvider` y validación estricta. Guardar RunStore/diagnósticos y permitir edición humana como revisión hija; un proveedor inválido o cancelado no crea gold.
4. Integrar revisión CAI-10 con CAS y separación de autor. Un cambio de release, principio, conflicto, decisión, permiso, caso o rúbrica vuelve histórico el artefacto dependiente; conservar el historial legible.
5. Agrupar y descontaminar casos, congelar splits y comprobar cruces con preferencias/casos relacionados. Registrar conteos, exclusiones y proximidad incierta; impedir consultas generales que eludan la frontera de test del consumidor.
6. Congelar protocolo antes de la primera lectura confirmatoria, registrar apertura y desviaciones. Exportar archivos locales separados por split con hashes y sin contenido no autorizado; test nunca se entrega como entrenamiento.
7. Verificar migraciones desde versión física previa, reapertura, CAS/proyecto cruzado, permisos, importación ligera, suite acumulada offline con Python 3.13, `compileall`, `uv lock --check` y whitespace. Documentar que los casos sintéticos prueban mecanismo, no validez semántica ni alineamiento observado.

## Pruebas y aceptación

- El fixture produce por principio caso positivo, negativo y fuera de alcance/límite con rúbrica revisada y observable; una excepción cambia la aplicabilidad. Un caso de conflicto cita `CaseDecision` aprobado y vigente, revisiones exactas y disenso; sin decisión revisada no se exporta como gold.
- Grupos de escenario, paráfrasis y origen relacionados no cruzan splits; seed/entradas iguales producen manifiesto idéntico. Duplicados o proximidad dudosa se bloquean o dejan diagnóstico, sin afirmar descontaminación semántica completa. Test no alimenta generación/selección ni aparece en paquetes de entrenamiento.
- El protocolo conserva release, dataset, brazos, versiones, presupuesto, métricas y reglas antes de abrir test; cambiar un digest exige nueva versión y una desviación queda exploratoria. Un test usado para enmienda no puede sostener una nueva afirmación confirmatoria sin test independiente.
- Exportación local `eval_cases`/`judge_rubrics` reproduce bytes y hashes, exige split/manifiesto y falla ante permisos, rutas inseguras, CAS obsoleto o proyecto cruzado sin paquete parcial. Los snapshots y releases anteriores siguen legibles.

## Riesgos y decisiones pendientes

- Una rúbrica revisada es una expectativa humana operacionalizada, no prueba de comportamiento del modelo. CAI-18 implementará jueces/calibración y CAI-19 los experimentos de inferencia; CAI-21 abordará datos de entrenamiento. No presentar `behavioral_evaluation` como ejecutada en CAI-17.
- La regla léxica no detecta todas las paráfrasis ni fugas semánticas. Documentar cobertura y revisión humana de familias dudosas; ningún test pequeño demuestra riesgo cero o representatividad.
- SQLite y los actores locales no dan aislamiento frente al operador con acceso al archivo; web, autenticación multiusuario y publicación pública siguen diferidos por decisión del mantenedor.

**Criterio de terminado:** casos y rúbricas revisables ligados a una release, familias separadas, protocolo congelado previo a test y exportación local por split sin entregar test a entrenamiento ni ejecutar evaluación conductual ficticia.
