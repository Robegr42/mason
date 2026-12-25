# CAI-13 — Captura de preferencias, razones y particiones

**Estado:** implementado con límites; ver `docs/constitution/preferences.md`.

**Fuente:** `MASON_CONSTITUTIONAL_AI_SPEC.md` §5.1 (`PreferenceRecord`), §9.1, §11.4 y §17 (CAI-13).

**Dependencias:** CAI-10 para aportaciones/consentimiento y CAI-12 para el proyecto constitucional local. El trabajo de CAI-11/12 está presente en el árbol compartido pero aún sin commit al redactar este plan; no modificarlo como parte de la planificación. CAI-14 consumirá solo datasets y splits congelados aquí.

## Objetivo y punto de partida

Registrar o importar comparaciones A/B de forma reproducible, con razón opcional, valores declarados, origen humano/IA/fixture, orden mostrado, actores seudónimos y grupos de fuga. Producir un dataset versionado con `train/dev/test` separado **antes** de inducir principios. La captura no aprueba normas ni crea datos de entrenamiento.

El checkout no tiene `PreferenceRecord`, almacén de preferencias ni asignación de splits. Sí tiene JSON canónico y CAS (`mason/contracts`, CAI-02), `StatementInput` con consentimiento/visibilidad y linaje (CAI-10), `Origin.feedback_ids` para futuros candidatos, RunStore y CLI `mason constitution`. `SourcePermission.TRAINING` pertenece a fuentes documentales y no autoriza por sí solo el uso de respuestas o razones de participantes.

## Impacto arquitectónico y contratos

- Separar **par** de **anotación**: `PreferencePair` inmutable identifica proyecto, escenario y versión, prompt/contexto autorizado, dos respuestas con IDs estables y texto exacto, idioma, ámbito, familia y procedencia. Su identidad canónica no depende de cuál respuesta se muestra como A. `PreferenceAnnotation` append-only conserva el orden mostrado, actor seudónimo, origen `human | ai | synthetic_fixture`, elección por ID estable o `tie | abstain | both_bad`, razón opcional, referencias de valores declarados, momento y posible anotación sustituida. Así se admiten varios votos y correcciones sin sobrescribir el pasado.
- Canonicalizar el par mediante IDs/digests de las respuestas sin normalizar Unicode ni perder texto. Una inversión A/B conserva el mismo par y el mismo vencedor canónico, pero registra el orden presentado. Rechazar respuestas idénticas para una preferencia binaria y entradas con etiquetas que no correspondan a los IDs mostrados. `tie`, `abstain`, `both_bad` y no aplicable quedan distinguibles; su elegibilidad para pares binarios es falsa y **ningún exportador DPO** se crea en este lote.
- Reutilizar `StatementInput` para valores humanos declarados, con `channel` explícito y referencia ID/digest en la anotación; no copiar la razón de un par como si fuese una declaración general de valor. La ausencia de razón sigue siendo `None`, nunca texto inventado. Registrar origen de declaraciones IA/fixture de modo explícito; no presentarlas como testimonios humanos.
- La identidad humana es un seudónimo entregado por el importador/operador, sin guardar el mapa de identidad real en el artefacto. Exigir finalidad/consentimiento explícitos para inducción, evaluación y cualquier uso posterior de entrenamiento; por defecto, entrenamiento no autorizado. Una retirada o cambio de visibilidad se registra como evento append-only y excluye el registro de nuevos datasets/runs, conservando el historial local con acceso restringido. No prometer anonimato fuerte ni borrado físico automático en SQLite.
- Importar JSONL UTF-8 estricto, con schema versionado, límites de tamaño y validación de campos desconocidos, duplicados, IDs, grupos, permisos y referencias. API Python para registrar un par/anotación y consultar por proyecto, escenario, actor seudónimo, origen y elección; CLI local mínima bajo `mason constitution preferences` para importar y resumir sin mostrar respuestas privadas por defecto. No crear UI web, autenticación multiusuario ni Task API ficticia.
- Crear `PreferenceDatasetManifest` append-only con registros/digests exactos, política de consentimiento y partición versionada, seed, algoritmo, grupos y conteos por split/origen/elección/orden. El split se fija por familia de escenario y relaciones conocidas; la política declara si también agrupa por autor/documento. Pares idénticos o familias vinculadas no pueden caer en splits distintos; conflictos de agrupación se bloquean o ponen en cuarentena, sin reclasificar silenciosamente test. Nuevas anotaciones requieren nuevo manifiesto; una retirada vuelve histórico el anterior.
- Definir un contrato de lectura por split: CAI-14 recibe `train` para generación y `dev` para selección; `test` solo se abre para evaluación confirmatoria final. Versionar el acceso y comprobar el digest del manifiesto. No exponer test por consultas convenientes que evadan el contrato.

## Operaciones de archivos previstas

| Operación | Ruta orientativa | Responsabilidad |
|---|---|---|
| Crear | `mason/constitution/preferences/models.py`, `validation.py`, `service.py` | Pares, anotaciones, permisos, correcciones, consultas y manifiestos estrictos. |
| Crear | `mason/constitution/preferences/importers.py`, `splits.py`, `ports.py` | JSONL local y separación por grupos antes de inducción; puerto de lectura controlada por split. |
| Actualizar | `mason/constitution/persistence/ports.py`, `sqlite.py`, `migrations/m0009_preferences.py`, `migrations/__init__.py` | Tablas append-only, índices, CAS, aislamiento, migración idempotente y verificación de referencias. Confirmar número físico al implementar. |
| Actualizar | `mason/constitution/governance/cli.py` | Comandos mínimos de importación/estado con salida privada protegida por la API local. |
| Crear | `tests/constitution/test_preferences.py`, `test_preference_splits.py`, `test_preference_import.py` | Orden invertido, votos no binarios, consentimiento, duplicados, leakage y round-trip. |
| Crear/actualizar al ejecutar | `docs/constitution/preferences.md`, `docs/constitution/implementation-status.md`, `docs/constitution/persistence.md`, `AGENTS.md` | Contrato real, privacidad, límites y verificación. |

## Pasos de ejecución

1. Congelar fixtures con A/B y B/A del mismo par, elección A y B, empate, abstención, `both_bad`, razón ausente, anotadores múltiples, origen humano/IA/fixture y valor humano enlazado. Especificar códigos de error y elegibilidad binaria antes de importar datos.
2. Definir modelos canónicos y política de finalidad/consentimiento. Comprobar referencias a `StatementInput` y versiones actuales; registrar correcciones/retiradas sin reescribir anotaciones. Los manifiestos de runs no contienen prompts, respuestas ni seudónimos en claro.
3. Implementar importador JSONL y comandos/API con validación previa y lote atómico CAS. Un archivo parcialmente inválido no produce medio dataset; IDs repetidos con bytes distintos se rechazan, reimportación idéntica es idempotente cuando el contrato lo permita.
4. Construir grupos de fuga a partir de familia, escenario, documento y política de actor declarada; detectar duplicados exactos entre grupos. Asignar `train/dev/test` determinísticamente con seed y proporciones versionadas, congelar el manifiesto y fallar con diagnóstico si no hay grupos suficientes para el protocolo solicitado.
5. Exponer lecturas separadas por split/origen/finalidad. Verificar que el consumidor CAI-14 no pueda incluir test en generación/selección y que la retirada de consentimiento marque histórico el dataset.
6. Ejecutar migración desde el esquema físico actual, reapertura, aislamiento y suite completa offline con Python 3.13. Documentar que los conteos no equivalen a representatividad social y que la identidad local no autentica participantes.

## Pruebas y aceptación

- A/B invertido conserva pareja y preferencia canónica, mientras que cada presentación queda auditada; una razón ausente no aparece por inferencia. Humano, IA y fixture se distinguen en serialización, filtros e informes.
- Empate, abstención, `both_bad` y falta de aplicabilidad no producen `chosen/rejected`; el export de entrenamiento continúa fuera de alcance. Un valor declarado conserva vínculo y digest del `StatementInput` exacto.
- Familias, documentos o pares duplicados del fixture no cruzan splits; seed y entradas iguales producen manifiesto idéntico. Un cambio de consentimiento, origen, orden o agrupación altera el digest o bloquea reutilización.
- Importación inválida, CAS obsoleto, proyecto cruzado, referencia rota, versión futura, migración repetida y reapertura no dejan estado parcial. El núcleo sigue importable sin modelos ni red.
- La suite `unittest` acumulada, `compileall`, `uv lock --check` y chequeo de whitespace pasan con CPython 3.13; no se requieren proveedores de pago ni datos personales reales.

## Riesgos y decisiones pendientes

- Un seudónimo no es anonimato ni autenticación. La visibilidad local de CAI-10 y los permisos del archivo SQLite definen la frontera actual; web y multiusuario quedan aplazados por decisión del mantenedor.
- Datos humanos pequeños o sesgados no permiten inferir consenso. Guardar conteos, desacuerdo y procedencia sin promover una mayoría a autoridad normativa.
- La política de agrupación por actor puede concentrar todos los ejemplos en un único componente; fallar y pedir más grupos es preferible a filtrar información de test.
- No conectar preferencias con SFT/DPO todavía: CAI-21 definirá ese contrato junto al consumidor y los permisos de entrenamiento.

**Criterio de terminado:** pares y anotaciones reproducibles, consentidos y separados por grupos quedan disponibles para CAI-14 sin fugas de test ni conversiones binarias indebidas. No se induce ni ratifica una norma.


**Resultado:** captura local con migración `0009`, consentimientos append-only, importación JSONL y CLI, manifiestos congelados y lectura restringida por finalidad. La suite acumulada pasó con 235 pruebas; `compileall`, `uv lock --check` y `git diff --check` pasaron. Los límites de identidad, privacidad local, representatividad y exportación DPO permanecen vigentes.
