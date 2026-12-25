# Preferencias, consentimiento y particiones (CAI-13)

`mason.constitution.preferences` registra pares A/B y anotaciones por separado. `PreferencePair` ordena sus dos respuestas por ID estable y calcula `pair_id` a partir del JSON canónico, conservando el texto y Unicode exactos. `PreferenceAnnotation` conserva el orden mostrado, la elección como ID de respuesta o `tie`, `abstain`, `both_bad`, `not_applicable`, origen (`human`, `ai`, `synthetic_fixture`), seudónimo, razón opcional, declaraciones de valor y consentimiento. `binary_choice(pair)` devuelve los dos IDs solo para una elección binaria; los demás casos devuelven `None`. Dos respuestas textualmente idénticas no admiten elección binaria. La razón de una comparación nunca se convierte en declaración de valor.

Las declaraciones referenciadas son `StatementInput` CAI-10 existentes: su ID y digest, actor, consentimiento y visibilidad se comprueban, y una nueva versión vuelve histórica la referencia. El origen de la anotación es explícito; `StatementInput.channel` conserva el canal declarado y no se presenta una declaración IA o fixture como testimonio humano.

## Captura e importación

```python
from mason.constitution.preferences import (
    Response, PreferencePair, PreferenceAnnotation, register_batch,
)

pair = PreferencePair(project_id=project_id, scenario_id="scenario-1",
    scenario_version="1.0", family_id="family-1", prompt="Pregunta sintética",
    context=None, responses=(Response(response_id="response-1", text="Primera"),
                             Response(response_id="response-2", text="Segunda")),
    language="es", scope="general")
vote = PreferenceAnnotation(project_id=project_id, annotation_id="annotation-1",
    pair_id=pair.pair_id, actor_pseudonym="participant-1", origin="synthetic_fixture",
    displayed_order=("response-2", "response-1"), choice="response-1",
    timestamp_utc="2026-12-25T00:00:00Z", purposes=("evaluation", "induction"),
    visibility="private", reason=None)
state = register_batch(store, project_id, (pair,), (vote,), expected_revision=revision)
```

Cada finalidad (`induction`, `evaluation`, `training`) requiere consentimiento explícito; no se infiere entrenamiento de otra finalidad ni de `SourcePermission`. La tupla de finalidades está ordenada. `ConsentEvent` añade cambios de finalidad, visibilidad o retirada sin reescribir la anotación. Las correcciones usan `supersedes`, conservan el mismo actor/origen/par y no ramifican una corrección previa. No se guarda ningún mapa entre seudónimos e identidad real.

La importación acepta JSONL UTF-8 con un objeto por línea, `record_type` y `schema_version: "1.0"`; los objetos son los resultados exactos de `pair.to_dict()`, `vote.to_dict()` o `ConsentEvent.to_dict()`. Las anotaciones se procesan en orden y una corrección debe venir después del registro al que sustituye. Hay límites de 10 MiB por archivo y 256 KiB por línea. Campos desconocidos, claves JSON duplicadas, versiones desconocidas, IDs, referencias, consentimiento, proyecto o CAS inválidos rechazan el lote completo. Reimportar los mismos bytes canónicos con CAS vigente es idempotente.

```bash
mason constitution preferences import-jsonl <db> <project> <archivo.jsonl> <revision_actual>
mason constitution preferences summary <db> <project> <actor_seudonimo> induction
mason constitution preferences freeze <db> <project> <dataset_id> <actor_seudonimo> <seed> <revision_actual>
```

El resumen CLI no imprime prompts, respuestas, razones ni seudónimos. La lectura local por API distingue autor privado y miembros de política local para contenido de visibilidad `project`. Esta frontera no autentica personas ni protege frente a quien pueda leer el archivo SQLite; deben controlarse los permisos del archivo y no se promete anonimato fuerte ni borrado físico automático.

## Splits y lectura para CAI-14

`create_dataset` agrupa transitivamente por familia de escenario, escenario y duplicado exacto (prompt, contexto y textos de respuestas); por defecto también por documento y opcionalmente por actor. Requiere al menos tres componentes independientes y fija `train`, `dev`, `test` con semilla y proporciones enteras versionadas; las proporciones se aproximan por número de grupos, no de votos. Un manifiesto anterior bloquea su asignación en nuevos datasets; reglas de agrupación ya usadas no se debilitan. Si una relación nueva une componentes congelados en splits distintos, se rechaza un manifiesto nuevo y los anteriores no son legibles hasta resolver el conflicto. El manifiesto contiene IDs y digests de anotaciones y consentimiento, digest de entradas, grupo, algoritmo, política, semilla y conteos por split/origen/elección/orden; no incluye campos de texto ni el campo de seudónimo. Los IDs los aporta el importador y no deben codificar nombres, seudónimos ni otros datos personales. La CLI de congelación muestra solo el total de test, sin desglosar sus elecciones; el creador local que recibe el manifiesto completo por API sí puede ver los conteos agregados de test y no debe usarlos para selección.

```python
from mason.constitution.preferences import create_dataset, read_split

manifest = create_dataset(store, project_id, "dataset-1", seed="semilla-fija",
    actor_id="participant-1", expected_revision=revision)
train = read_split(store, project_id, manifest.dataset_id,
    manifest_digest=manifest.digest_sha256, split="train", use="generation",
    actor_id="participant-1", origin="human")
dev = read_split(store, project_id, manifest.dataset_id,
    manifest_digest=manifest.digest_sha256, split="dev", use="selection",
    actor_id="participant-1")
test = read_split(store, project_id, manifest.dataset_id,
    manifest_digest=manifest.digest_sha256, split="test", use="confirmatory",
    actor_id="participant-1", confirmatory=True)
```

Test requiere consentimiento de evaluación y confirmación explícita; train/dev requieren un dataset y consentimiento de inducción. Un dataset creado solo para evaluación admite lectura confirmatoria de test, pero no generación ni selección. El contrato restringe el propósito declarado por el consumidor, pero la identidad local y el booleano de confirmación no constituyen autenticación ni prueban que una evaluación sea realmente final. Cambios en anotaciones, consentimiento, declaraciones de valor o agrupaciones relevantes invalidan el manifiesto; los registros históricos no se eliminan. Después de congelar cualquier dataset, la consulta general de contenido queda cerrada para evitar evadir la separación train/dev/test; el resumen indica `requires_split_access` y los consumidores deben usar `read_split`. Los nuevos registros necesitan otro manifiesto.

No existe exportador DPO ni entrenamiento en CAI-13. Los conteos no prueban representatividad ni convierten mayorías en autoridad normativa. Las pruebas usan datos sintéticos, sin red ni modelos.
