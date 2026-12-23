# CAI-00 — Reconocimiento e integración del fork

**Estado:** ejecutado (CAI-00 completado)

**Fuente:** `MASON_CONSTITUTIONAL_AI_SPEC.md`, §0, §3, §15–17, §20

**Dependencias:** ninguna

**Resultado esperado:** mapa verificable de integración y ADR que habiliten CAI-01 sin cambiar la arquitectura por suposición.

## Objetivo

Examinar el checkout completo de Mason y fijar las fronteras iniciales del subsistema constitucional: ubicación del paquete, contratos compartidos con curaduría, configuración y tareas, proveedores, persistencia/seguimiento, CLI, dependencias, versión de Python y pruebas. Registrar qué está implementado, qué solo está especificado y qué decisión requiere el mantenedor.

## Punto de partida comprobado al redactar el plan

- `mason/cli.py` registra `chat`, `merge` y `export`; no existe `mason run` ni Task API.
- `mason/chat.py` y `mason/merge.py` usan librerías de modelos; `mason/convert.py` termina en `NotImplemented`.
- `pyproject.toml` declara Python >=3.13, Hatchling, Typer, Rich, BeaverDB, lingo-ai, Transformers, PEFT, llama-cpp-python y Unsloth como dependencias directas. El README presenta Unsloth como opcional, discrepancia a documentar.
- No existen `mason/data`, `mason/constitution`, integración de BeaverDB, proveedor reutilizable ni tests en este checkout. Las dos especificaciones están presentes como propuestas. `AGENTS.md` distingue visión y realidad.

Volver a comprobar estos puntos al ejecutar CAI-00; el checkout puede cambiar.

## Impacto arquitectónico y archivos previstos

Este lote es de reconocimiento y decisiones. No debe refactorizar ni añadir dependencias.

| Operación | Ruta propuesta | Contenido |
|---|---|---|
| Crear | `docs/constitution/integration-map.md` | Inventario con rutas/símbolos reales, contratos ausentes, puntos de unión y riesgos de importación. Si aún no existe `docs/`, crear solo la ruta necesaria. |
| Crear | `docs/constitution/adr/0001-constitutional-integration.md` | Decisión sobre ubicación del núcleo, frontera con curaduría, Task API/CLI, versión Python, dependencias, persistencia y proveedor; alternativas, consecuencias y asuntos pendientes. |
| Crear si hace falta | `docs/constitution/implementation-status.md` | Estado de CAI-00/01 y evidencias; solo si resulta útil como registro para lotes posteriores. |
| Modificar si se necesita | `AGENTS.md` | Corregir hechos que la inspección contradiga, sin convertir propuestas en APIs existentes. |

Las rutas documentales son propuestas y pueden ajustarse a una convención existente descubierta durante la inspección.

## Pasos de ejecución

1. Leer `AGENTS.md`, ambas especificaciones, `README.md`, `pyproject.toml`, `uv.lock` y todo el paquete `mason`; registrar rama y estado Git sin tocar cambios ajenos.
2. Inventariar símbolos, comandos, importaciones y dependencias de `mason`. Verificar si BeaverDB y lingo-ai están solo declarados o si hay código que los use. Comprobar si hay tests, configuración YAML, Task API, registro de providers, seguimiento y tareas fuera de los nombres previstos.
3. Ejecutar el baseline disponible de forma proporcionada: compilación/importación y ayuda de la CLI si el entorno ya tiene dependencias; tests existentes si aparecen. Registrar comando, entorno, resultado y bloqueos. No instalar runtimes pesados ni descargar modelos solo para este reconocimiento. Separar fallos preexistentes de ausencia de pruebas.
4. Dibujar los flujos reales y futuros: núcleo constitucional → adaptadores de DocumentIR/curaduría, proveedor, repositorio/tracker y Task API/CLI. Marcar cada borde como implementado, propuesto o pendiente. El núcleo no debe importar `chat`, `merge`, `convert` ni iniciar GPU/red al importarse.
5. Redactar ADR con una elección mínima para CAI-01. Evaluar `mason/constitution` frente a convenciones reales; tipos de stdlib frente a una biblioteca de esquemas; serialización canónica; estrategia de imports diferidos. Identificar qué parte de persistencia y permisos se pospone hasta CAI-02/03.
6. Revisar explícitamente la compatibilidad Python >=3.13 y el empaquetado actual. Documentar la discrepancia de Unsloth, pero no cambiar dependencias globales en CAI-00.
7. Validar el mapa y ADR contra `CORPUS_PIPELINE_SPEC.md`: fuente/revisión, `EvidenceSpan`, finalidad y permisos deben tener un contrato compartido; la autoridad normativa pertenece al harness. Marcar como decisión abierta cualquier campo o semántica que las specs no fijen de forma compatible.

## Verificación y criterio de terminado

- El mapa cita archivos y símbolos del checkout y distingue claramente existente, propuesto y ausente.
- El baseline queda registrado con resultados reproducibles o una razón concreta por la que no se pudo ejecutar; no se afirma que exista una suite cuando no existe.
- El ADR documenta rutas, dependencias, Python, configuración/CLI, proveedor y persistencia, con una decisión inicial para CAI-01 y límites de los lotes siguientes.
- La frontera con curaduría y el import del núcleo sin cargas de ML están definidos. Ninguna funcionalidad de CAI-01 o posterior se presenta como implementada.
- `git diff --check` pasa para los documentos creados y no hay refactor del código existente.

## Riesgos y decisiones abiertas

- El diseño de `DocumentIR` aún es propuesto; CAI-01 puede definir referencias tipadas mínimas, pero la materialización de fuentes y la verificación de spans pertenecen a CAI-03.
- No se conoce si BeaverDB cubre transacciones, CAS o integridad referencial. Evaluarlo antes de escoger el repositorio de CAI-02; no asumirlo por la dependencia declarada.
- El nombre de la Task API y la forma del YAML no están implementados. Registrar un punto de integración, no crear una segunda CLI ni un orquestador provisional.
- Cualquier cambio global de empaquetado o política de autoridad que exceda el núcleo necesita una decisión explícita del mantenedor.

## Siguiente lote

CAI-01 comienza cuando el ADR haya fijado la ubicación y las reglas de los tipos y la serialización. No requiere que Data Curation, BeaverDB o la Task API estén implementados.

## Evidencia de ejecución

- Mapa de integración: `docs/constitution/integration-map.md`.
- Decisión de integración: `docs/constitution/adr/0001-constitutional-integration.md`.
- Estado y baseline reproducible: `docs/constitution/implementation-status.md`.
- Código, dependencias y `pyproject.toml`/`uv.lock` sin cambios en este lote.
