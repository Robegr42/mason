# Releases constitucionales (CAI-12)

La release es una instantánea inmutable de una composición y sus revisiones, relaciones, conflictos, fuentes y casos pertinentes. No utiliza el grafo mutable al compilar. El registro de ratificación conserva actor y rol local, fecha, motivo, digests del contenido, informe y política, y revisión CAS. El historial de eventos y el puntero activo son independientes del contenido; ratificar activa la release, y un permiso distinto permite retirar o reactivar una release histórica no retirada.

## Política y validación

El proyecto debe tener gobernanza ejecutable. La referencia `ratification_policy` debe identificar exactamente la política de gobernanza vigente, o un mantenedor debe vincular ambas explícitamente mediante `bind_ratification_policy` con motivo, evento y CAS. La política debe conceder por separado `validate_draft`, `prepare_ratification` y `ratify` sobre `draft`. Las operaciones de retirada y activación requieren `withdraw_release` y `activate_release` respectivamente. Se respeta la separación de autoría configurada; la identidad local no autentica a una persona y no hay quorum ni firmas.

La validación humana vincula el informe intrínseco y el digest exacto del contenido en su evento. `prepare_ratification` solo acepta un borrador `VALIDATED` y vuelve a comprobar ese informe. `ratify` exige el estado preparado, política vigente, autorización, CAS, versión semántica y clasificación/changelog declarados por la persona, y `confirmed_activation=True`. Cambiar los insumos o la política invalida la preparación. Para validaciones antiguas sin vínculo al informe, o después de un cambio de política, se recalcula el informe y se realiza otra revisión humana `validate_draft`; tras esta, debe prepararse nuevamente.

```python
from mason.constitution.releases import preview_ratification, prepare_ratification, ratify

preview = preview_ratification(store, project_id, draft_id, actor_id="ratifier")
state = prepare_ratification(store, project_id, draft_id, actor_id="ratifier",
    event_id="ready-1", reason="Revisión completa", expected_revision=store.get_state(project_id).revision)
release = ratify(store, project_id, draft_id, actor_id="ratifier", event_id="ratify-1",
    release_id="release-1", version="1.0.0", changelog="Primera release",
    change_classification="major", reason="Aprobada", expected_revision=state.revision,
    confirmed_activation=True)
```

`preview_ratification` devuelve informe y diff sin escribir. `compare_snapshots` compara estructuralmente revisiones, relaciones, fuentes identificadas por `source_id` y `source_revision`, y casos, y avisa del posible impacto en evaluaciones y datasets; no decide compatibilidad semántica. La clasificación de versión es una decisión humana, no una conclusión del diff.

## Exportación

`export_release(store, project_id, release_id, root=directorio_existente, package_name="paquete")` escribe un paquete local con `constitution.json`, `constitution.md`, `constitution.yaml`, `graph.json` y `manifest.json`. El manifiesto contiene hashes de archivos y mapeo de revisiones a secciones y punteros JSON. YAML usa el subconjunto JSON de YAML 1.2, sin parser adicional en producción. Se escriben archivos temporales y se publica el directorio mediante rename atómico sin sobrescritura; repetir con bytes idénticos es idempotente, y un paquete distinto, incompleto o manipulado falla. La publicación requiere `renameat2` con `RENAME_NOREPLACE`; si no está disponible, falla sin publicar. `dry_run=True` devuelve bytes sin crear archivos.

La exportación local omite decisiones, casos y texto fuente completos; conserva las cláusulas aprobadas y sus referencias. La exportación pública falla cerrada: el modelo de permisos actual no tiene una finalidad de publicación ni una política concreta de redacción. No debe interpretarse el permiso `constitutional_sources` como autorización de publicación. La instantánea interna puede contener información sensible y debe protegerse como auditoría local.

La CLI agrupa `report`, `release-diff`, `ratification-preview`, `bind-ratification-policy`, `prepare-ratification`, `ratify` y `export-release` bajo `mason constitution`. `ratify` requiere `--activate`. Todas las salidas declaran `behavioral_evaluation=not_run`: ni la validación intrínseca ni la ratificación demuestran comportamiento o alineamiento observado. No hay Task API, prompts con presupuesto ni datasets SFT/DPO en este lote.

El gate offline integrado ejecuta extracción explícita e implícita opt-in y normalización reales, con decisiones humanas simuladas en las pruebas. El recorrido CLI reanudable se describe a continuación.

## Demostración offline reanudable

`mason constitution mvp-demo` crea un proyecto **exclusivamente sintético** en un directorio nuevo; no ingiere documentos del usuario. El inicio registra tres TXT/Markdown de demostración, ejecuta extracción explícita y `extract_implicit(enabled=True)` con respuestas predefinidas de `FakeProvider`, y ejecuta `normalize_project`. El proveedor falso nunca usa la red. Los permisos `allow_remote_processing` en esas fuentes son parte del fixture sintético exigido por el ejecutor; no autorizan transmitir documentos de terceros.

```bash
mason constitution mvp-demo start /tmp/mason-demo
mason constitution mvp-demo status /tmp/mason-demo/mvp.sqlite3
```

`start` se niega a usar un directorio existente para no sobrescribir archivos. Si se interrumpe durante la creación, inspeccione el directorio parcial y elija otro nuevo; no se reanuda automáticamente esa primera etapa. Después, los comandos operan sobre SQLite y pueden invocarse en momentos distintos. `status` muestra la revisión CAS actual, candidatos, sugerencias, tareas y revisiones; copie los IDs de su salida. Los actores `author`, `reviewer`, `auditor` y `ratifier` son identidades locales sintéticas, no autenticación.

1. Antes de cambiar candidatos, ponga en cola la sugerencia del cluster de duplicados con `mvp-demo queue-suggestion <db> <cluster_id> <task_id> <event_id>`. La normalización es una propuesta: no fusiona candidatos ni los aprueba. La revisión debe ocurrir mientras la normalización siga vigente.
2. Para cada tarea, consulte la revisión actual con `mvp-demo status <db>` y use `constitution review claim <db> mvp-synthetic <task_id> reviewer <evento_claim> <motivo> <revision>`. Vuelva a consultar la revisión y decida con `constitution review decide <db> mvp-synthetic <task_id> reviewer <evento_decision> approve <justificacion> <revision>`. Puede elegir `reject` para una sugerencia o candidato. Cada evento y tarea requiere ID nuevo. La persona escoge el resultado; ningún comando decide por ella.
3. Por cada candidato que desee conservar, use `mvp-demo queue-candidate <db> <candidate_id> <task_id> <evento>` y efectúe las dos operaciones de revisión anteriores. Solo un candidato aprobado puede pasar a `mvp-demo propose <db> <candidate_id> <principle_id> <revision_id> <content_type> <modality> <motivo> <evento>`. Por ejemplo, para el candidato implícito la persona puede elegir `behavioral_principle guidance`; para la prohibición explícita, `hard_constraint prohibition`. La selección de tipo y modalidad es explícita: si el candidato ya declara uno de esos campos, debe conservarse; la propuesta conserva además texto, evidencia, condiciones y excepciones. La propuesta aún no está aprobada.
4. Ponga cada revisión propuesta en cola con `mvp-demo queue-target <db> principle_revision <revision_id> <task_id> <evento>`. Revísela mediante `review claim` y `review decide`; para aprobar indique `--new-revision-id <id_aprobado>`. El ID nuevo identifica la revisión aprobada. La persona puede rechazar en vez de aprobar. La CLI de revisión también permite inspeccionar tareas con `review detail`.
5. Opcionalmente, señale una tensión entre dos revisiones aprobadas con `mvp-demo record-conflict <db> <conflict_id> <id1,id2> conditional_coapplication critical <descripcion>`. Este registro es solo una sospecha humana. Para confirmarlo, abrirlo y resolverlo, cree tres tareas sucesivas con `mvp-demo queue-target <db> conflict <conflict_id> <task_id> <evento>` y use `review claim`/`review decide` con el actor `auditor` y acciones respectivas `confirm_conflict`, `open_conflict` y `resolve_conflict`; proporcione justificaciones humanas. El flujo no resuelve conflictos automáticamente.
6. Sintetice únicamente las revisiones aprobadas elegidas con `mvp-demo draft <db> /tmp/mason-demo <id_aprobado1,id_aprobado2>`. Se vuelve a leer y verificar cada fuente local; un archivo alterado falla. Examine el informe: un borrador bloqueado no se puede validar. Ponga un borrador revisable en cola con `mvp-demo queue-target <db> draft <draft_id> <task_id> <evento>` y use `auditor` para `review claim` y `review decide ... validate_draft ...`.
7. Consulte `constitution ratification-preview <db> mvp-synthetic <draft_id> ratifier`, prepare con `constitution prepare-ratification <db> mvp-synthetic <draft_id> ratifier <evento> <motivo> <revision>`, y ratifique con `constitution ratify <db> mvp-synthetic <draft_id> ratifier <evento> <release_id> 1.0.0 <changelog> major <motivo> <revision> --activate`. La versión, clasificación, changelog y activación son decisiones explícitas. Exporte con `constitution export-release <db> mvp-synthetic <release_id> ratifier /tmp/mason-demo paquete`.

La prueba `tests/constitution/test_mvp_workflow.py` ejecuta estas rutas de extracción y normalización reales y llega a una release tras decisiones humanas simuladas por el test, incluida la revisión de conflicto. `tests/constitution/test_constitution_mvp.py` sigue comprobando por separado corrección editorial y otros casos con revisiones sintéticas preparadas. No hay Task API, proveedor real, entrenamiento, evaluación conductual ni publicación pública en esta demostración.

## Autoridad efectiva

El rol `ratifier` de la demostración es un ejemplo configurable. La autorización efectiva depende de la acción `ratify` sobre `draft` en la política vigente y de los controles de preparación, validación y confirmación. La política puede conceder esa acción a un rol con otro nombre. La sesión conversacional carece de facultades para ratificar.
