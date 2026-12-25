# CAI-10 — Deliberación reanudable y gobernanza local

**Estado:** implementado con límites; ver `docs/constitution/governance.md`.

**Verificación:** suite final de 177 pruebas descubiertas con Python 3.13 y `ResourceWarning` como error: 176 ejecutadas OK y una prueba de CLI omitida por ausencia de `typer`/`rich` en el entorno local. Las pruebas enfocadas incluyen aprobación, activación y bloqueo de reemplazo directo de relación y de retroceso de borrador validado. Identidad local seleccionada sin autenticación fuerte; delegación y quorum efectivos quedan fuera de esta implementación.

**Fuente:** `MASON_CONSTITUTIONAL_AI_SPEC.md` §1.2 (RF-07, RF-15, RF-16), §5.1, §7.4, §8, §14 y §17 (CAI-10). **Dependencias:** CAI-02 y CAI-09 aceptados; revisar los límites de CAI-03/07/08. CAI-11/12 consumen decisiones, pero ratificación de releases queda fuera de este lote.

## Objetivo y punto de partida

Ofrecer una cola local de revisión humana que pueda pausarse y reanudarse, con edición/versiones, permisos comprobados, decisiones justificadas, casos resueltos y linaje de aportaciones. Hoy `ConstitutionProject.actors` es una lista de IDs, `PolicyReference` no contiene reglas, `ReviewDecision.actor_role` es texto sin autorización, `EntityBatch` permite escrituras directas y `RunStore` verifica hashes al reanudar. No existe cola, identidad autenticada, política de roles, `StatementInput`, `EditorialTransformation` ni `CaseDecision`. La CLI actual solo tiene `chat`, `merge` y `export`; no existe Task API/YAML ejecutable de Mason.

## Impacto arquitectónico y contratos

- Definir `GovernancePolicy` versionada con digest y asignaciones `actor_id -> roles` para `maintainer`, `contributor`, `reviewer`, `ratifier`, `observer`, más matriz explícita `acción × tipo de objetivo`, separación de revisión/aprobación cuando aplique y reglas de delegación. El valor por defecto para acciones normativas es denegar. La autoridad normativa se decide aquí, no en permisos de fuente ni en resultados del proveedor. Un bootstrap local registra quién configuró la política y su versión; no usar `actor_role` proporcionado por el cliente como prueba.
- En modo inicial monooperador, el usuario local identifica explícitamente al actor seleccionado y el repositorio comprueba su asignación persistida. Esto delimita **autorización de flujo**, no autenticación fuerte: no exponer el servicio a clientes remotos ni afirmar seguridad multiusuario hasta añadir autenticación/ACL. Registrar esta frontera en API y CLI.
- `ReviewTask` conserva tipo, prioridad y razón explicable, objetivo exacto `(id, revision/digest)`, fuentes/spans, opciones, estado `queued/claimed/decided/deferred`, actor asignado y política/snapshot vigentes. Se crea desde propuestas CAI-07, grafo CAI-08 y conflictos CAI-09 mediante adaptadores explícitos; nunca acepta por timeout o ausencia de respuesta. Posponer una tarea requiere evento y motivo; reanudar exige mismo digest o nueva tarea.
- Un comando de decisión verifica en **una transacción** actor/rol/política, estado y digest del objetivo, versión CAS del proyecto, transición permitida y justificación. Emite `ReviewDecision` append-only y cambio de estado/nueva revisión; una corrección crea evento hijo. Impedir que `SQLiteStore.commit` directo eluda estas comprobaciones para proyectos gobernados y transiciones protegidas. Mantener compatibilidad de lectura con datos v1; documentar tratamiento explícito de proyectos heredados sin política ejecutable.
- `StatementInput` es inmutable por revisión y guarda texto original, actor, canal, consentimiento/visibilidad y objeciones según política de privacidad. `EditorialTransformation` registra `rewrite`, `translate`, `merge`, `split`, `exclude` con entradas/salidas exactas, actor, motivo y diferencias o hashes protegidos. Ninguna edición borra aportaciones ni atribuye literalmente al autor una reformulación ajena. Una fusión/división crea identidades/revisiones nuevas y relaciones de linaje, sin colapsar miembros anteriores.
- `CaseDecision` es una revisión inmutable de un caso humano: hechos relevantes y omitidos, revisiones aplicables exactas, condiciones/excepciones, decisión, justificación, alternativas, disenso, conflicto/testigo relacionados, actor y eventos de aprobación. Corregirlo crea revisión/sustitución; cambiar una regla o política lo marca pendiente de revalidación. La similitud de casos solo recupera precedentes candidatos; no aplica resolución ni crea nueva obligación.
- Extender con compatibilidad el destino de `ReviewDecision` para casos, tareas y sugerencias revisables, y registrar digest de objetivo/política en un contrato versionado o entidad de prueba vinculada. `expected_revision_id` v1 no cubre candidatos, clusters ni conflictos; no fingir que basta para CAS. La política de ratificación de release y quorum efectivo se reserva a CAI-12.

## Operaciones de archivos previstas

| Operación | Ruta orientativa | Responsabilidad |
|---|---|---|
| Crear | `mason/constitution/governance/models.py`, `policy.py`, `review.py`, `lineage.py`, `cases.py` | Política, tareas, comandos autorizados, aportaciones y casos. |
| Actualizar | `mason/constitution/core/models.py`, `validation.py` | Extensión versionada de destinos/decisiones y invariantes de revisión, con JSON v1 legible. |
| Actualizar | `mason/constitution/persistence/ports.py`, `sqlite.py`, `migrations/` | Cola/eventos, actores/política, linaje/casos, índices, CAS y guardas de escrituras protegidas. Usar siguiente versión física libre tras CAI-09. |
| Crear | `mason/constitution/api/review.py` o servicio equivalente | API Python tipada para listar, reclamar, decidir, diferir y reanudar. |
| Actualizar con prudencia | `mason/cli.py` y subcomando constitucional | Wrapper fino bajo `mason`, sin segunda CLI raíz ni Task API/YAML inventada; conservar `chat/merge/export`. |
| Crear | `tests/constitution/test_governance.py`, `test_review_flow.py`, `test_editorial_lineage.py`, `test_case_decisions.py` | Permisos, concurrencia, reanudación, linaje, privacidad y compatibilidad. |
| Actualizar al ejecutar | `docs/constitution/governance.md`, `implementation-status.md`, `AGENTS.md` | Modelo de confianza, API/CLI real, límites y evidencia. |

## Pasos de ejecución

1. Cerrar un contrato local de política/actor y una matriz mínima de acciones. Definir bootstrap, cambios de política, separación de funciones y tratamiento de proyectos heredados. Congelar fixtures de roles antes de implementar la cola.
2. Añadir entidades canónicas estrictas y migración append-only. Mantener lectura de `ReviewDecision`/snapshots v1; validar referencias y digests cruzados de fuente, candidato, revisión, relación, conflicto y normalización.
3. Construir generadores de tareas que solo propongan revisión, con prioridad/causa explicable y deduplicación por objetivo/digest. Persistir tareas/claims/decisiones como eventos; las vistas de estado pueden derivarse. No abrir transacción durante una pausa humana.
4. Implementar `submit_review` y operaciones de claim/defer/resume con CAS y autorización en la frontera de persistencia. Para proyectos gobernados, rechazar aprobación, resolución, asignación de autoridad y activación de precedencia por `commit` no autorizado; un cambio de política invalida comandos pendientes.
5. Implementar edición como nueva revisión y linaje editorial completo. Probar `rewrite/translate/merge/split/exclude`, consentimiento/objeción, lectura restringida y conservación de la versión original. Una propuesta de CAI-07 solo se convierte en relación/principio mediante esta acción explícita.
6. Implementar `CaseDecision` revisado a partir de testigos CAI-09, con decisión y disenso humanos, obsolescencia al cambiar revisiones/política y enlaces a conflicto y futuros `TestCase` (CAI-17); no crear precedencia automática.
7. Exponer API Python y un subcomando de revisión en la CLI actual con listados, detalle, decisión explícita y pendientes. El CLI no preselecciona aprobaciones. Si la carga de `mason.cli` importa modelos pesados, introducir carga diferida sin romper comandos existentes. TUI rica y Task API/YAML quedan para integración posterior si aún no existen.
8. Ejecutar una demo offline con pausa/reanudación, dos actores y roles distintos, edición y conflicto; documentar auditoría y las limitaciones de identidad local antes de declarar aceptado el lote.

## Pruebas y aceptación

- Actor sin rol, rol falso en la petición, política obsoleta, digest de objetivo distinto y CAS vencido bloquean la decisión; no queda decisión ni cambio de estado parcial. El acceso directo al repositorio tampoco salta el control en proyectos gobernados.
- Reclamar/diferir/reanudar conserva tareas y eventos tras reabrir SQLite; silencio y timeout no aprueban nada. Una tarea obsoleta requiere recalcular o revisar de nuevo, nunca aplicar la decisión al objetivo actualizado.
- Aprobar/rechazar/editar/fusionar/dividir conserva todas las revisiones, fuentes, evaluaciones y aportaciones originales. La edición crea una revisión nueva; un actor no autorizado no activa `OVERRIDES` ni resuelve un conflicto.
- Un caso humano conserva hechos, alternativas, razón y disenso, enlazados a revisiones exactas; una enmienda lo marca pendiente de revalidación y no modifica la decisión histórica.
- CLI bajo `mason` y API ofrecen el mismo contrato, con pruebas offline y fixtures sintéticos. Suite `unittest` acumulada con Python 3.13; migración idempotente y lectura de snapshots anteriores.

## Riesgos y decisiones pendientes

- Acordar la política concreta de quién puede aprobar cada tipo, separación de funciones y quorum. El plan propone un esquema configurable, no impone una gobernanza universal. La ratificación de releases pertenece a CAI-12.
- La identidad local seleccionada por el operador no es autenticación segura. Antes de un servicio multiusuario se necesitan autenticación, ACL y pruebas de aislamiento adicionales.
- Consentimiento, visibilidad, retención y tratamiento de objeciones de aportaciones humanas necesitan una política de proyecto; no publicar texto privado en reportes o CLI por defecto.
- La CLI constitucional se integra con Typer existente; no afirmar existencia de `mason run`, Task API ni configuración YAML ejecutable mientras no estén implementados.

**Criterio de terminado:** la deliberación local es reanudable y auditable, las decisiones normativas pasan por política y CAS comprobados, y casos/aportaciones mantienen su linaje sin simular ratificación ni autoridad automática.
