# Módulos, overlays, composición y variantes idiomáticas (CAI-24)

CAI-24 permite componer un núcleo constitucional general con módulos de dominio
y variantes de idioma sin transferir autoridad, permisos ni excepciones de forma
implícita. Los manifiestos, políticas, vistas candidatas y variantes son
artefactos inmutables con digest propio; **una vista candidata no es una
release**, no se puede exportar como release ni activar y no convierte por sí
sola una regla de dominio en norma del proyecto.

## Manifiestos de módulo

`ModuleManifest` (`mason/constitution/modules/models.py`) declara:

- `manifest_id`, `module_id`, versión y tipo `core` u `overlay`;
- proyecto, autor local, `release_id` y `release_digest_sha256` de una release
  ratificada existente;
- `Scope` de perfiles/dominios, `authority_ref` y `PolicyReference` de autoridad
  que debe coincidir con la política del proyecto;
- revisiones incluidas con `principle_id`, `revision_id` y digest exacto;
- fuentes y permisos declarados (`ModuleSourcePermission` con finalidad y estado;
  para uso constitucional deben ser `constitutional_sources`/`allowed`);
- dependencias exactas (`manifest_id` y digest).

`register_module_manifest` exige permiso `register_module` sobre
`module_manifest`, CAS del proyecto y que cada revisión pertenezca a la release
exacta, siga aprobada y vigente, y que las fuentes referenciadas tengan permiso
constitucional permitido en todas sus versiones. Una release retirada, un
digest distinto, una fuente denegada o una revisión histórica se rechazan de
forma cerrada (`SOURCE_NOT_AUTHORIZED`, `STALE_REVISION`, `REFERENCE_MISMATCH`).
Registrar un manifiesto no modifica ni reescribe la release fuente.

## Política de composición y reglas revisadas

`CompositionPolicy` congela antes de componer:

- la referencia exacta al manifiesto base `core` y a los overlays permitidos;
- el `Scope` combinado autorizado y `combined_authority_ref`;
- el digest de la política de gobernanza vigente al congelarla;
- referencias a reglas revisadas (`CompositionRuleRef` con digest y decisión).

`CompositionRule` declara dos clases explícitas: `precedence` (quién prevalece en
un ámbito) y `exception_scope` (hasta dónde alcanza una excepción). Una regla se
registra con permiso `register_composition_rule`, se revisa en la cola CAI-10
con `approve`/`reject` sobre `composition_rule`, y solo puede entrar en una
política congelada si la decisión humana aprobada coincide con el digest exacto
de la regla. `freeze_composition_policy` exige `freeze_composition_policy` sobre
`composition_policy`, CAS y coherencia con la política de gobernanza vigente.
Cambiar la política de gobernanza invalida la política congelada.

## Vista candidata, colisiones y ámbitos

`compose_project_modules` (servicio con CAS y evento `composition_view_created`)
llama a la función pura `compose_view` y persiste un `CompositionView` con:

- mapping determinista revisión → módulo (`manifest_id`, `module_id`, digest);
- revisiones incluidas y relaciones efectivas;
- reglas usadas (`authorized_rule_ids`) y releases fuente exactas;
- hallazgos tipados (`CompositionFinding`) y estado `candidate`,
  `requires_review` o `blocked`.

La composición detecta y hace visibles:

- manifiestos o dependencias ausentes o con digest distinto;
- releases retiradas, revisiones cambiadas/históricas y fuentes no autorizadas;
- colisión de `revision_id` o `principle_id` entre módulos;
- ámbitos de módulo fuera de la política o inciertos;
- texto idéntico con tipo, modalidad, condiciones o excepciones incompatibles;
- señales de conflicto CAI-09 en las revisiones compuestas (registros de
  conflicto y análisis de runs de conflicto no resueltos/dismissed);
- relaciones `overrides` o `exception_to` entre módulos sin regla revisada.

Un cruce de módulos `overrides` exige una regla `precedence` aplicable; si falta
queda `requires_review` y la relación no se incluye. Un cruce `exception_to`
exige una regla `exception_scope`; si falta queda `requires_review` y no se
filtra la excepción. Si la regla intenta ampliar una excepción fuera del ámbito
de su revisión/módulo fuente, el resultado es `blocked`
(`EXCEPTION_SCOPE_ESCALATION`) y la relación se omite. Una excepción declarada
en una revisión de overlay permanece asociada a esa revisión y a su ámbito; no
se copia al núcleo ni a otro dominio por similitud textual.

`precedence`/`exception_scope` con ámbito insuficiente o no demostrable dejan
`requires_review` o `blocked`; nunca se infiere autoridad por el texto.

## Revisión humana y borrador/ratificación con linaje

La gobernanza local añade objetivos `module_manifest`, `composition_policy`,
`composition_rule`, `composition_view` y `language_variant`, y acciones
`register_module`, `register_composition_rule`, `freeze_composition_policy`,
`compose_modules`, `submit_language_variant`, `authorize_composition`,
`freeze_module_evaluation`, `run_module_evaluation` y `evaluate` implícita vía
`approve`/`reject`. Las revisiones usan la cola CAI-10 y conservan
separación de autor cuando la política lo exige; las identidades locales no son
autenticación.

Para crear un borrador autorizado de composición:

1. la vista no debe estar `blocked` ni obsoleta frente a releases/revisiones;
2. debe existir una decisión humana `approve` vigente sobre `composition_view`
   con el digest exacto de la vista;
3. debe existir una decisión `authorize_composition` vigente de un actor
   autorizado (`authorize_composition` sobre `composition_view`), también con
   el digest exacto;
4. `create_authorized_composition_draft` requiere `authorize_composition` por el
   actor llamante, CAS, y lector documental cuando las fuentes lo requieran.

El borrador se crea con el flujo CAI-11 (`synthesize`) seleccionando exactamente
las revisiones de la vista y se enlaza mediante `CompositionDraftLink`. La
validación intrínseca, preparación y ratificación siguen siendo las de CAI-10/12.
Al ratificar, la nueva release conserva un snapshot con `module_lineage`:
vista y digest, política de composición, decisiones humanas, manifiestos con
digest y releases fuente con digest. Las releases originales y sus bytes/digests
permanecen inmutables; una vista experimental no se escribe en
`constitution_releases`, no se exporta con `export_release` y no se activa con
`change_active_release`.

## Variantes por idioma

`LanguageVariant` enlaza una revisión original exacta (principio, revisión y
digest), idioma, texto, responsable, origen explícito (`human_reviewed`,
`synthetic_fixture`, `reviewed_import`), alcance y estado de equivalencia
`reviewed` o `uncertain`. El texto se conserva exactamente: no se aplica NFC,
NFD, NFKC ni ninguna normalización Unicode, y no hay traducción automática ni
proveedor remoto.

Una variante se registra con permiso `submit_language_variant` sobre
`language_variant` y se revisa con `approve`/`reject` en la cola CAI-10. Solo
una variante `reviewed` con aprobación vigente bajo la política actual se usa
para compilar. Una variante `uncertain` no sustituye texto normativo. Un cambio
de revisión fuente (nueva revisión hija o digest distinto) invalida la variante
anterior; tampoco se usan variantes no aprobadas.

`project_composition_view_language` / `project_language_snapshot` aplican una
`LanguageSelectionPolicy` explícita:

- `error`: falla cerrada si falta una variante revisada aprobada;
- `original`: fallback explícito a la formulación aprobada original, con
  diagnóstico `language_fallback_original:...`;
- `named`: fallback explícito a otra variante aprobada de un idioma nombrado,
  con diagnóstico `language_fallback:...`; si tampoco existe, falla cerrada.

La proyección devuelve una copia del snapshot para compilación/evaluación; no
modifica el snapshot persistido ni la release. `compile_prompt` y
`select_prompt_revisions` aceptan `PromptProjection` opcional (módulos,
overrides ya revisados y diagnósticos). Sin proyección, la salida y los digests
de los prompts históricos no cambian. La proyección conserva restricciones,
condiciones y excepciones; un ámbito fuera de política se diagnostica y no se
oculta. Cambiar el estado de variantes después de congelar un protocolo de
evaluación invalida su digest de entrada.

## Evaluación controlada por módulo e idioma

`freeze_module_evaluation_protocol` congela una vista, casos sintéticos base,
de dominio, de excepción y multilingües, brazos (`base`, `overlay`,
`composición`), políticas de idioma, política de selección de prompt, modelo
objetivo local, juez local, presupuestos y digest de variantes. La ejecución
`run_module_evaluation` usa el compilador y presupuestos CAI-19 y la plantilla
y parser de jueces CAI-18, sin crear una release a partir de la vista. Rechaza
modelos o jueces remotos y presupuestos de coste estricto sin garantía de coste
conocido.

El reporte inmutable (`ModuleEvaluationReport`) es explícitamente provisional:
`classification=provisional`, `human_gold=absent`, `training_allowed=false`.
Incluye métricas por brazo y por idioma con numerador, denominador y estado
`undefined` si el denominador es cero; cobertura por categoría/brazo/idioma;
fallos críticos visibles; utilidad; uso y coste conocido o desconocido; y
resultados por caso con revisiones incluidas, diagnósticos de variante/fallback
y errores de formulación ausente. No guarda texto de respuestas ni de casos.
Un fixture sintético no demuestra mejora universal, fidelidad semántica ni
equivalencia humana entre idiomas.

## Persistencia, migración y orden de integración

La migración física `0019` (`migrations/m0019_modules.py`) crea
`module_artifacts(project_id, artifact_type, artifact_id, subject_id, sequence,
canonical_json, digest_sha256)` con índices por tipo/asunto. Todas las
escrituras usan transacción y CAS del proyecto; los artefactos son inmutables,
aislados por proyecto y participan en el digest de estado cuando existen. Leer
un JSON, digest o `record_type` manipulado produce `CORRUPT_RECORD`.

La secuencia en `main` es `0017` (CAI-21), `0018` (CAI-23) y `0019` (CAI-24).
Para evitar fallar en silencio, `apply_migrations` comprueba que toda
migración con versión ≤ la versión física registrada tenga su nombre en
`store_meta`; si una base creada en una rama con `0019` se abre tras fusionar
migraciones intermedias ausentes, falla cerrada con `CORRUPT_STORE` y exige un
plan de migración explícito. Las pruebas de integración ejercitan la actualización
de bases de prueba desde las versiones 17 y 18 hasta la versión física actual.

## CLI y límites

La CLI constitucional expone `mason constitution modules` con
`register-manifest`, `register-rule`, `freeze-policy`, `compose`, `show-view`,
`list-views`, `create-draft` y `register-variant`; las revisiones usan
`mason constitution review`. Todos los comandos llaman a la misma API local y
respetan CAS, permisos y actores seleccionados localmente.

Límites y decisiones abiertas:

- No hay traducción remota, normalización Unicode ni inferencia automática de
  equivalencia semántica; la revisión competente por idioma es humana.
- No hay gold humano por idioma ni calibración real; la evaluación es
  provisional y sintética.
- Los dominios, idiomas y reglas de precedencia/excepción no son obligatorios
  para Mason; se fijan solo cuando exista un caso de uso concreto.
- La gobernanza local no autentica personas ni ofrece quorum/firmas; SQLite no
  cifra. Quien controle el archivo o ejecute código arbitrario puede eludir la
  API.
- La vista candidata y los manifiestos no conceden autoridad normativa; solo el
  flujo de revisión, síntesis, validación y ratificación CAI-12 crea una release.

## Protocolo de evaluación 1.1

Pasar `token_counter` y `judge_token_counter` tanto a `freeze_module_evaluation_protocol` como a `run_module_evaluation`. Ambos deben identificar modelo, revisión, tokenizador y huella de plantilla y declarar conteo exacto o cota garantizada. El contador del juez ha de contemplar el formato y el esquema que use ese proveedor. Se rechazan presupuestos de previsualización. El cambio de contador invalida la ejecución antes de generar. Los registros 1.0 conservan su serialización histórica y requieren congelar un protocolo nuevo para ejecutar.
