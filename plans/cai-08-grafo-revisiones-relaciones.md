# CAI-08 — Grafo de revisiones y relaciones tipadas

**Estado:** implementado con límites; ver `docs/constitution/graph.md`.

**Fuente:** `MASON_CONSTITUTIONAL_AI_SPEC.md` §5.1, §7.2, §17 (CAI-08). **Dependencia:** CAI-07 implementado con límites.

## Objetivo y punto de partida

Construir una vista consultable y exportable de revisiones exactas y relaciones tipadas, con diagnóstico de ciclos, ámbito, precedencia propuesta y obsolescencia. El núcleo ya define `PrincipleIdentity`, `PrincipleRevision`, `Relation`, sus enums y referencias básicas en `validate_snapshot`; SQLite ya persiste revisiones inmutables y relaciones reemplazables con CAS. No existe servicio de grafo, consulta por fuente/ámbito, evaluación tipada de ciclos ni exportación de subgrafos. `NormalizationRun` contiene sugerencias sobre **candidatos**, no relaciones aprobadas ni revisiones de principios.

## Impacto arquitectónico y contratos

- Crear una proyección `GraphSnapshot` derivada de `ConstitutionSnapshot` y del estado/digest del repositorio. Cada nodo referencia `(project_id, principle_id, revision_id, revision_digest)`; cada arista conserva el `Relation` original, su digest y los dos extremos exactos. La exportación JSON canónica incluye versión de algoritmo, estado del proyecto, diagnósticos y cobertura de consultas; no reescribe el IR.
- Definir «revisión vigente» por cadena de `parent_revision_id` dentro de una identidad: las hojas son vigentes solo si no hay una sustitución posterior válida. Si hay ramas, devolver varias hojas y diagnóstico; no elegir una por fecha o título. Una arista a una revisión anterior sigue histórica y se marca obsoleta para el análisis actual sin cambiar su fila.
- Aplicar reglas por `RelationKind`: `equivalent_to` y `conflicts_with` son simétricas para consulta; `refines`, `overrides`, `depends_on`, `exception_to`, `derived_from` y `supersedes` conservan dirección; `supports` puede tener ciclos. Rechazar autorreferencias y referencias cruzadas de proyecto. Los ciclos temporales de linaje/sustitución son inválidos; los de refinamiento y precedencia coaplicable se diagnostican; los de soporte no son error por sí mismos. `conflicts_with` exige `ConflictRecord` correspondiente, como ya exige el núcleo.
- La comparación de `Scope` y condiciones es conservadora y ternaria: solapamiento demostrado, separación demostrada o desconocido. Las etiquetas libres y excepciones textuales no prueban aplicabilidad ni autoridad. Un ciclo de `overrides` solo se declara coaplicable cuando el solapamiento se demuestra; lo demás queda pendiente de revisión.
- `OVERRIDES` y `EXCEPTION_TO` no adquieren fuerza por una puntuación o una arista propuesta. Hasta CAI-10, la salida de precedencia es una **propuesta/análisis**; no se activa ni aprueba automáticamente. Las relaciones `ACTIVE` heredadas se leen y señalan como carentes de prueba de autoridad si no hay decisión/política verificable, sin romper snapshots v1.
- Las consultas por fuente resuelven `Origin.evidence_span_ids` contra los contratos CAI-03; un span desconocido, no autorizado o de otro proyecto produce diagnóstico/omisión explícita. El índice en memoria se construye una vez por snapshot; búsquedas por nodo, vecindad, tipo, fuente, ámbito y estado no realizan comparación cuadrática global.

## Operaciones de archivos previstas

| Operación | Ruta orientativa | Responsabilidad |
|---|---|---|
| Crear | `mason/constitution/graph/models.py`, `build.py`, `queries.py`, `export.py` | Proyección inmutable, reglas tipadas, consultas y JSON canónico. |
| Actualizar | `mason/constitution/core/validation.py` | Invariantes locales de relación y ciclos comprobables; preservar lectura de registros v1. |
| Actualizar si hace falta | `mason/constitution/persistence/ports.py`, `sqlite.py`, `migrations/` | Consultas o índices medidos; reutilizar la tabla `relations` y CAS existentes. No añadir migración solo por la vista derivada. |
| Crear | `tests/constitution/test_graph.py` | Fixtures sintéticos de dirección, ámbito, ciclos, linaje, fuente y exportación. |
| Actualizar al ejecutar | `docs/constitution/graph.md`, `core-schema-v1.md`, `implementation-status.md`, `AGENTS.md` | Contrato real, compatibilidad y evidencia. |

## Pasos de ejecución

1. Congelar fixtures con dos identidades y varias revisiones, ramas, aristas simétricas/direccionales, ámbitos iguales/disjuntos/indeterminados, fuente verificable y arista histórica. Medir los tipos de ciclos por separado.
2. Construir el índice de identidades, revisiones y relaciones desde un snapshot consistente, validando proyecto, digests y linaje. Rechazar IDs ausentes o cruzados; conservar entidades originales.
3. Implementar reglas de relación con diagnósticos tipados. No usar una única detección de ciclos para clases con semánticas distintas. Mantener un límite explícito de nodos/aristas o recorrido por componente para evitar análisis no acotado.
4. Exponer consultas por principio/revisión, vecinos, `RelationKind`, fuente, ámbito y revisión obsoleta. Devolver «desconocido» cuando la aplicabilidad textual o la autoridad no pueda resolverse.
5. Exportar grafo/subgrafo a JSON canónico con IDs y digests exactos, sin texto privado de fuentes salvo autorización explícita; comprobar round-trip y determinismo. GraphML y NetworkX quedan opcionales, sin dependencia global nueva.
6. Integrar el servicio con `PersistenceStore` y `RunStore` solo si el análisis deja un artefacto persistido; en tal caso, ligar input/config/política y output digest, y conservar el snapshot histórico. Validar CAS al registrar nuevas relaciones, sin promover sugerencias CAI-07 a aristas automáticamente.
7. Documentar el contrato de precedencia que CAI-09 puede inspeccionar y CAI-10 podrá autorizar, junto a los límites de `Scope` y de relaciones heredadas.

## Pruebas y aceptación

- Los extremos de una relación son revisiones exactas del mismo proyecto; una edición posterior deja la arista histórica visible y marcada obsoleta para el grafo vigente.
- `equivalent_to` se consulta en ambas direcciones sin duplicar el registro; `refines` conserva dirección; un ciclo `supports` es admisible, uno de `supersedes` se rechaza y un ciclo de precedencia coaplicable se diagnostica.
- Ámbitos demostrablemente disjuntos no producen ciclo coaplicable; ámbitos o condiciones no estructurados producen `unknown`, nunca una precedencia inventada.
- La consulta por fuente conserva los spans y digests verificables. Exportaciones equivalentes dan los mismos bytes/digest; lecturas de snapshots previos siguen funcionando.
- Suite `unittest` acumulada con Python 3.13 y `ResourceWarning` como error; importación del núcleo sin modelos, red ni dependencias nuevas.

## Riesgos y decisiones pendientes

- `Scope` solo contiene etiquetas de perfil/dominio; su ontología y la semántica de `general` no están formalizadas. No inferir jerarquía de nombres. Registrar `unknown` y dejar la política de aplicabilidad configurable para una fase posterior.
- La autorización de `OVERRIDES`/`EXCEPTION_TO` requiere la política de CAI-10. CAI-08 entrega análisis y referencias, sin decisión normativa ni ratificación.
- La conversión de `Candidate` a `PrincipleRevision` es una acción editorial futura; los clusters CAI-07 no son identidades de principio.

**Criterio de terminado:** existe un grafo offline reproducible de revisiones exactas con consultas, exportación y diagnósticos tipados; ninguna arista propuesta o heredada crea autoridad por sí sola.

## Evidencia de ejecución

- Implementación: `mason/constitution/graph/` construye una proyección inmutable desde el repositorio existente, con digest de estado, linaje de revisiones, referencias de fuente autorizada, consultas indexadas, reglas de ciclos por tipo y exportación JSON canónica.
- No se añadió migración: las revisiones y relaciones ya persisten en CAI-02 con CAS. El grafo no ofrece comandos de escritura ni convierte candidatos CAI-07 en principios.
- Pruebas enfocadas: `tests/constitution/test_graph.py` cubre round-trip, direccionalidad, fuente y permisos, obsolescencia, ramas, ciclos de refinamiento y precedencia, ámbitos disjuntos, condiciones inciertas, autoridad no verificada y límites.
- Suite acumulada: `PYTHONPATH=. .venv/bin/python3 -W error::ResourceWarning -m unittest discover -s tests -t . -q` → 141 pruebas OK con Python 3.13 (132 previas y 9 de CAI-08).
- Límites: `Scope` y condiciones siguen siendo texto/etiquetas sin ontología; no hay política de autoridad ejecutable, decisión humana, grafo persistido independiente ni GraphML. Una arista `ACTIVE` heredada no se considera prueba de autoridad.
