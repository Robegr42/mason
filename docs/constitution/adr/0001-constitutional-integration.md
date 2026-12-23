# ADR-0001: Integración mínima del subsistema Constitutional AI en Mason

- **Estado:** aceptado como base para CAI-01; las decisiones de empaquetado global y persistencia que afecten a todo Mason quedan sujetas a validación del mantenedor.
- **Fecha:** 22 de diciembre de 2026.
- **Lote:** CAI-00.
- **Mapa de referencia:** `docs/constitution/integration-map.md`.
- **Fuentes:** `MASON_CONSTITUTIONAL_AI_SPEC.md` (§0, §3, §14–§20), `CORPUS_PIPELINE_SPEC.md` (§0, §3.3, §13–§18), `AGENTS.md`, `pyproject.toml`, `uv.lock` y código real de `mason/`.

## Contexto

Mason es un fork con una CLI Typer mínima (`merge`, `chat` y `export`) y sin Task API, `mason run`, pipeline documental, persistencia integrada ni pruebas. El README y las dos especificaciones describen una visión más amplia que debe distinguirse del código existente. La inspección de CAI-00 verificó:

- `mason/__init__.py` solo expone `__version__ = "0.1.0"`; importar el paquete base es ligero.
- `mason/cli.py` importa `chat`, `merge` y `convert` en el nivel superior; `chat` importa `torch` y `transformers`, y `convert` importa `llama_cpp`. El núcleo constitucional no puede depender de la CLI ni de esos módulos.
- `mason/merge.py` hace imports diferidos de `torch`, `transformers` y `peft` dentro de la función; es un precedente de carga perezosa, no un contrato reutilizable para el núcleo.
- El proyecto declara Python `>=3.13`, Hatchling, paquete `mason`, distribución `mason-ai` y entrada `mason = mason.cli:app`. `uv.lock` resuelve 109 paquetes, pero el entorno no está materializado; el Python del sistema es 3.12.3 y existe un Python gestionado 3.13.12.
- `beaver-db`, `lingo-ai`, `llama-cpp-python`, `peft`, `rich`, `transformers`, `typer` y `unsloth` están declarados en `pyproject.toml`/`uv.lock`. Ningún módulo de `mason/` usa `beaver-db` ni `lingo-ai`.
- El README presenta Unsloth como extra opcional; `pyproject.toml` lo declara dependencia directa obligatoria. `pyyaml` está en el lock como dependencia transitiva, no directa. `pytest` y `jsonschema` no están en el lock.
- No existe suite de pruebas ni código `mason.constitution` o `mason.data`.

## Decisión

### 1. Ubicación y dirección de dependencias

1. El subsistema constitucional se integra como subpaquete interno de Mason en `mason/constitution/`, con el núcleo en `mason/constitution/core/`. No se crea una distribución, servicio, CLI raíz ni entrypoint independiente. La entrada existente `mason = mason.cli:app` sigue siendo la única.
2. Los contratos que cruzan la frontera entre Data Curation y Constitutional AI viven en un paquete neutral `mason/contracts/`, propiedad de la plataforma común y no de ninguno de los dos subsistemas. Sus módulos solo usan la biblioteca estándar y no importan `mason.data`, `mason.constitution`, la CLI ni bibliotecas de modelos.
3. Dirección de importaciones permitida:

   ```text
   mason.cli ──(adaptador futuro)──> Task API / mason.constitution
   mason.constitution ──> mason.contracts
   mason.data ──> mason.contracts
   mason.contracts ──> biblioteca estándar
   ```

   `mason.contracts` no importa a ninguno de los subsistemas. `mason.constitution` no importa `mason.data` directamente en el núcleo; el puente documental es un adaptador posterior en `mason/constitution/sources/`. El núcleo no importa `mason.cli`, `mason.chat`, `mason.merge`, `mason.convert`, `torch`, `transformers`, `peft`, `llama_cpp`, `unsloth` ni ninguna API de red/GPU.

4. CAI-01 crea solo los módulos y tipos indispensables para el núcleo y el contrato compartido. No se añaden árboles de módulos vacíos para lotes futuros (`persistence`, `providers`, `evaluation`, `compilation`, etc. se crean cuando su lote los implemente).

### 2. Contrato compartido con Data Curation

1. `mason/contracts/` define, desde CAI-01 y en la medida necesaria para el núcleo, valores inmutables compartidos:
   - `SourceRecord`: identidad estable de proyecto/fuente/revisión, documento asociado, procedencia y metadatos comunes, hashes y permisos declarados.
   - `DocumentRevision`: referencia de revisión documental con identidad de fuente/documento, hashes original/derivado, versión de esquema y procedencia de generación cuando exista.
   - `EvidenceSpan`: anclaje exacto a revisión documental, bloque, offsets y hash de extracto, más localizadores opcionales.
   - `SourcePermission`: finalidad, estado, alcance y autorización de procesamiento remoto independiente (`allow_remote_processing`, desactivada por defecto).
   - Canonicalización JSON y digest SHA-256 compartidos.

   Los campos que no sean necesarios en CAI-01 se incorporan en los lotes que los consuman; cualquier ampliación mantiene compatibilidad y no duplica tipos.

2. `DocumentIR`, los bloques y el árbol de extracción pertenecen a Data Curation (`mason.data`). Constitutional AI no crea un segundo extractor ni otro `DocumentIR`. En CAI-03, `mason/constitution/sources/` adaptará un `DocumentIR` autorizado (o texto UTF-8 autorizado) a los contratos compartidos y solo consumirá revisiones y spans verificables.

3. Los offsets de `EvidenceSpan` son índices de puntos de código Unicode del texto exacto del bloque normalizado, base 0 y fin exclusivo; nunca bytes UTF-8 ni índices de Markdown renderizado. Un cambio de normalización produce una revisión nueva y no reescribe ni redirige spans antiguos. La verificación falla de forma explícita si cambia el hash, falta la revisión o no hay permiso.

4. La **autoridad normativa** pertenece exclusivamente a `mason.constitution`: asignación de autoridad, vigencia, ámbito, precedencia, conflictos, revisión y ratificación. No se almacena en `SourceRecord` ni la asigna Data Curation. `SourcePermission` (permiso de uso por finalidad) y autoridad son dimensiones separadas; una fuente extraída correctamente no adquiere autoridad ni permiso de entrenamiento o transmisión. El valor inicial de autoridad para fuentes nuevas es `unclassified`; la taxonomía y precedencia concretas se configuran por proyecto y requieren decisión humana.

### 3. Modelado, validación y serialización canónica

1. Para CAI-01 se usan `dataclasses` (inmutables cuando corresponda), enumeraciones y anotaciones de tipos de la biblioteca estándar, con validación explícita. No se añade Pydantic, `jsonschema`, `attrs` ni otra biblioteca de esquemas al núcleo. `pydantic` solo existe como dependencia transitiva de paquetes declarados y no se toma como contrato directo.
2. Las entidades normativas no usan `Any` de forma abierta. Los valores desconocidos se representan con `None` o un estado explícito; los campos de extensión, si existen, usan un alias JSON tipado y acotado. Los enums y estados inválidos se rechazan con diagnósticos estructurados; no se corrigen silenciosamente ni se coercionan cadenas a tipos normativos.
3. La validación local comprueba tipos, estados y campos obligatorios. La validación de referencias cruzadas (identificadores existentes, revisiones exactas, destinos de relaciones) se hace mediante funciones explícitas de validación del agregado, devolviendo diagnósticos con código estable. Ningún constructor ni validador crea aprobaciones, autoridad o releases por inferencia.
4. El formato canónico para hashes y round-trip es JSON UTF-8:
   - claves de objeto ordenadas por punto de código, separadores compactos y `ensure_ascii=False`;
   - booleanos, `null` y enteros en JSON estándar; se rechazan `NaN`, infinitos y valores no serializables; fechas/horas, si son semánticas, usan una representación documentada (UTC o ISO-8601 con zona) y no se convierten implícitamente;
   - el orden de las listas semánticas se preserva; las colecciones sin orden semántico se serializan como listas ordenadas de forma determinista o como mapas;
   - el serializador no muta el texto almacenado ni aplica normalización Unicode silenciosa; una normalización de contenido es una transformación versionada de la entidad correspondiente, nunca una alteración durante el hash de evidencia;
   - `schema_version` forma parte del contenido persistido/serializado; una versión desconocida se rechaza explícitamente;
   - el digest es SHA-256 en hexadecimal minúscula sobre los bytes UTF-8 del JSON canónico. Se excluyen únicamente campos derivados explícitamente (como el propio campo `digest`); los timestamps semánticos de decisiones o revisiones no se excluyen, y no se incluyen timestamps de renderizado.
5. Igual contenido canónico debe producir el mismo digest; cambiar cualquier campo semántico o el orden de una lista semántica debe cambiarlo. Los fixtures de CAI-01 deben demostrar round-trip, rechazo de estados/tipos inválidos, referencias inexistentes y digest estable.

### 4. Python, dependencias y pruebas

1. Se conserva `requires-python = ">=3.13"`, `.python-version = 3.13`, el backend Hatchling, el nombre `mason-ai`, el paquete `mason` y el script `mason = mason.cli:app`. La verificación de CAI-01 se ejecuta con un intérprete Python 3.13; el Python 3.12 del sistema no es el runtime soportado.
2. CAI-00 y CAI-01 no añaden dependencias ni modifican `pyproject.toml`/`uv.lock`. El núcleo y `mason.contracts` usan solo la biblioteca estándar y se importan sin cargar modelos, sin red y sin inicializar GPU. Cualquier dependencia nueva deberá justificarse en un lote posterior y, si afecta el empaquetado global, contar con aprobación explícita.
3. No se usa `pyyaml` en el núcleo de CAI-01: no es dependencia directa y la configuración YAML no forma parte de este lote. Cuando exista un loader compartido de Mason, los lotes de configuración lo reutilizarán; si se declara PyYAML, se hará con impacto y licencia revisados.
4. Las pruebas de CAI-01 se escriben con `unittest` de la biblioteca estándar, en rutas dedicadas bajo `tests/`, usan fixtures sintéticos y no descargan modelos ni llaman a servicios externos. Se evita añadir `pytest` como dependencia de desarrollo en CAI-01 porque no existe suite ni configuración previa y el cambio de empaquetado debe decidirse aparte. Las pruebas deben incluir como mínimo:
   - round-trip JSON de todos los tipos del núcleo y de `mason.contracts`;
   - rechazo de enums/estados/tipos inválidos y referencias a revisiones inexistentes;
   - igualdad de digest para el mismo contenido y cambio de digest ante cambios semánticos u orden de listas semánticas;
   - importación del núcleo en CPU que compruebe que no aparecen en `sys.modules` `torch`, `transformers`, `peft`, `llama_cpp`, `unsloth` ni `mason.cli`.

### 5. Configuración, Task API y CLI

1. CAI-01 expone una API Python en `mason.constitution` y no añade comandos CLI, archivos YAML de proyecto, `mason run` ni una Task API propia. El nombre y el esquema de la Task API común no están definidos en el checkout; inventarlos ahora crearía un contrato paralelo.
2. Cuando Mason defina su Task API/runner, el subsistema constitucional aportará un adaptador delgado para operaciones con efectos y consultas de solo lectura. Cualquier extensión Typer se registrará en la app existente `mason.cli:app`, sin crear una segunda raíz ni alterar `merge`, `chat` o `export` de modelos. La exportación constitucional no se confunde con el comando `export` de modelos.
3. No se toca en CAI-00/01 el acoplamiento de imports pesados de `mason.cli`; si la futura CLI constitucional necesita carga ligera, se propondrá un cambio de imports diferidos en la CLI con pruebas de regresión para los comandos existentes.

### 6. Persistencia, proveedores y seguimiento

1. CAI-01 no persiste entidades ni introduce almacenamiento. Los valores del núcleo se construyen, validan y serializan en memoria/JSON; no hay repositorio, migraciones, CAS ni `RunStore` en este lote.
2. En CAI-02 se evaluará primero `beaver-db`/el almacenamiento y tracker que Mason defina frente a los requisitos reales: transacciones, igualdad/compare-and-swap, integridad referencial, aislamiento por proyecto, control de revisión, retención y migraciones. La declaración en `pyproject.toml`/`uv.lock` no demuestra esas capacidades. Si no alcanza, se usará un adaptador local con `sqlite3` de la biblioteca estándar y/o archivos atómicos verificados detrás de puertos (`ConstitutionRepository`, `RunStore`), sin crear un segundo tracker de experimentos en paralelo. La fuente de verdad y las migraciones se documentarán antes de implementar.
3. Los proveedores quedan para CAI-04. Allí se definirá un puerto mínimo con `FakeProvider` determinista primero y se evaluará `lingo-ai` antes de asumir su API. El núcleo no importa SDK de proveedor; las llamadas externas serán opt-in por proyecto y fuente, con autorización explícita, presupuesto y sin secretos en configuración, artefactos o logs. Ningún proveedor recibe permiso de escritura sobre releases ni autoridad normativa.

## Alternativas consideradas y descartadas

| Alternativa | Motivo del descarte |
|---|---|
| Servicio, distribución o CLI raíz independiente | Duplicaría la integración de Mason y crearía otra raíz de ejecución; la especificación exige un subsistema interno y conservar `mason.cli:app`. |
| Ubicar los contratos compartidos en `mason.data` o `mason.constitution` | Invertiría la propiedad y la dirección de dependencias; Data Curation no debe depender del harness ni el núcleo de un subsistema aún ausente. `mason.contracts` mantiene la frontera neutral. |
| Usar Pydantic o `jsonschema` en CAI-01 | No son dependencias directas y añadirlas modificaría el empaquetado sin necesidad; `dataclasses` y validación explícita cubren el criterio del lote y mantienen el núcleo ligero. |
| Añadir YAML/configuración o Task API en CAI-01 | No existen loader ni Task API compartidos; se pospone a la integración común para no inventar contratos ni una segunda CLI. |
| Adoptar `beaver-db` directamente para el repositorio | Sus capacidades de transacción, CAS e integridad no están verificadas; CAI-02 debe evaluarlo antes de fijar el backend. |
| Añadir `pytest` o modificar extras de entrenamiento ahora | No hay suite previa y cambiar dependencias globales requiere decisión del mantenedor; `unittest` permite verificar CAI-01 sin tocar el empaquetado. |
| Implementar proveedores reales o evaluación en el núcleo | Pertenecen a CAI-04 y fases posteriores; el núcleo debe funcionar offline con fixtures y sin autoridad delegada a un modelo. |

## Consecuencias

- CAI-01 puede implementarse y verificarse sin instalar modelos ni dependencias nuevas, usando Python 3.13 y la biblioteca estándar.
- Aparece un paquete neutral pequeño `mason/contracts/` que ambos subsistemas deben respetar; las pruebas de importación y los ADR posteriores deben mantener su dirección de dependencia.
- La frontera de evidencia y permisos queda fijada antes de implementar el repositorio y el puente documental, reduciendo el riesgo de duplicar `DocumentIR` o mezclar autoridad con calidad/permiso.
- El backend de persistencia y el proveedor real siguen sin decidirse; esto es intencional y no bloquea CAI-01.
- La CLI actual seguirá siendo pesada al importarse y no ofrecerá comandos constitucionales hasta que exista un adaptador común; no se declara una funcionalidad CLI que no existe.
- El empaquetado mantiene la discrepancia de Unsloth y la ausencia de grupo de test; son deudas documentadas, no cambios implícitos de este lote.

## Asuntos pendientes que requieren decisión o lote posterior

1. Aprobación del mantenedor para una futura reorganización de dependencias globales (Unsloth como extra, separación de extras de entrenamiento y grupo de desarrollo para tests).
2. Definición del nombre, esquema y ciclo de vida de la Task API/YAML común de Mason; el adaptador constitucional se alineará con ella.
3. Resultado de la evaluación de `beaver-db` y del tracker de Mason en CAI-02 y elección del backend/fallback definitivo.
4. Evaluación de `lingo-ai` frente a un puerto propio de proveedores en CAI-04 y política de autorización de red por proyecto/fuente.
5. Política de autoridad normativa, roles, precedencia y ratificación por proyecto; el núcleo no fija un orden moral ni una jerarquía universal.
6. Ampliación exacta de `mason.contracts` para `ArtifactManifest`, snapshots y exportadores cuando los lotes correspondientes los necesiten.
7. Decisión sobre imports perezosos en `mason/cli.py` si una futura interfaz constitucional requiere arranque ligero.
