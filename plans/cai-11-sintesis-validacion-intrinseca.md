# CAI-11 — Síntesis determinista y validación intrínseca

**Estado:** implementado con límites; ver `docs/constitution/synthesis.md` para el contrato real.

**Fuente:** `MASON_CONSTITUTIONAL_AI_SPEC.md` §5, §7, §10.1–10.2 y §17 (CAI-11).

**Dependencia:** CAI-10, con los contratos de fuentes, evidencia, grafo y conflictos de CAI-03/06/08/09. CAI-12 consumirá el borrador y el informe exactos de este lote.

## Objetivo y punto de partida

Crear por API Python un borrador constitucional reproducible a partir de **revisiones exactas seleccionadas y aprobadas**, organizarlo sin reescribir normas y producir un informe intrínseco que explique cobertura, incertidumbre y bloqueadores. Una prueba offline deberá poder crear y examinar un borrador, pero no llamarlo release ni ratificarlo.

Al planificar, el checkout ya contenía `ConstitutionDraft` v1 (manifiesto, referencia de política, estado y decisiones), `DraftStatus`, almacenamiento SQLite, `build_graph`, análisis conservador de conflictos y la acción local `validate_draft`. Faltaban sintetizador, estructura de secciones, informe intrínseco persistido y una comprobación de ese informe antes de `validate_draft`. El `PolicyReference` del proyecto identifica políticas, pero no contiene por sí mismo una tabla ejecutable de autoridad normativa. `mason.data`, Task API, proveedor real y autenticación multiusuario no son prerrequisitos del lote.

## Impacto arquitectónico y contratos

- Añadir `synthesize(project_id, selected_revision_ids, config, expected_digest, ...)` y `validate_draft_intrinsically(project_id, draft_id, ...)` como servicios sin modelo ni red. La selección es explícita, ordenada canónicamente y ligada a revisiones actuales del mismo proyecto; no se infiere aprobación desde candidatos, similitud léxica o posición en una fuente. Un modo `all_approved_current` solo podrá usarse si el llamador lo pide de forma explícita.
- Conservar la serialización v1 de `ConstitutionDraft`. Guardar aparte un artefacto inmutable de composición que vincule `draft_id`, digest del **contenido** del borrador, revisiones y secciones ordenadas, configuración, política y digests de entradas. El contenido comprende manifiesto, `policy_ref`, `parent_release_id` y composición; excluye `status` y `decision_ids` para que una decisión de revisión no invalide su propia validación. Una edición semántica crea otro borrador/artefacto y conserva el anterior.
- Usar la organización del spec: propósito/rol, valores, principios generales, restricciones, módulos de dominio, metaprincipios y contexto no normativo. El preámbulo descriptivo puede usar metadatos del proyecto con atribución explícita; toda obligación, prohibición, permiso, condición y excepción proviene literalmente de una revisión aprobada. No generar cláusulas nuevas, resumir restricciones, convertir ejemplos en normas ni ordenar por una supuesta jerarquía moral.
- Crear `IntrinsicValidationReport` inmutable y canónico con ID, versión de reglas, proyecto/borrador/digest de contenido, digests de entradas pertinentes, hallazgos tipados (`blocker`, `warning`, `unknown`), cobertura por sección/fuente/ámbito y referencias exactas. Separar cobertura `known/partial/unknown` de ausencia de problemas. Registrar el digest completo del estado como procedencia, pero comprobar vigencia con los **insumos relevantes**: revisiones, relaciones y conflictos aplicables, fuentes/spans y permisos, configuración y políticas. Una tarea de revisión no relacionada no debe caducar el informe.
- El validador bloquea referencias rotas o históricas, revisiones no aprobadas, duplicados incompatibles, cambio de modalidad/condición/excepción, fuente sin permiso para `constitutional_sources`, evidencia exigida no verificable, autoridad requerida sin asignación comprobable, conflicto crítico abierto y ciclo de precedencia coaplicable. Distingue `unknown` en ámbito, evidencia o conflicto de una comprobación positiva. Una política de autoridad **aportada explícitamente** resuelve `authority_ref` contra IDs y digest del proyecto; si falta, la autoridad queda desconocida y bloquea las normas que la requieren. No imponer una política universal.
- Reutilizar `verify_span` y el lector curado para verificar texto cuando esté disponible; las fuentes sintéticas UTF-8 permiten la prueba offline. Un hash de span o una evaluación semántica provisional no bastan para afirmar verificación textual. No hacer OCR ni exigir `DocumentIR` real.
- Persistir composición, informe y borrador mediante CAS y transacción atómica en SQLite; usar `RunStore` con entradas/config/política versionadas, salida por digest y diagnóstico de fallo. Una caída entre commit y cierre del run deja un artefacto reconciliable, nunca una aprobación implícita.
- Endurecer `validate_draft` en proyectos gobernados: exigir informe vigente, sin bloqueadores y ligado al contenido exacto antes de permitir `REVIEWABLE → VALIDATED`. La operación sigue requiriendo tarea, actor y permiso CAI-10. Un informe o estado `VALIDATED` no equivale a `READY_FOR_RATIFICATION` ni a release. Documentar la compatibilidad de borradores históricos que no tienen informe y denegar su nueva validación hasta recalcularlo.

## Operaciones de archivos previstas

| Operación | Ruta orientativa | Responsabilidad |
|---|---|---|
| Crear | `mason/constitution/synthesis/models.py`, `service.py`, `validation.py` | Composición, selección determinista, hallazgos y validación intrínseca. |
| Crear | `mason/constitution/synthesis/ports.py` | Contratos de lectura de políticas de autoridad y artefactos, sin importar proveedor LLM. |
| Actualizar | `mason/constitution/persistence/ports.py`, `sqlite.py`, `migrations/m0007_draft_validation.py`, `migrations/__init__.py` | Artefactos append-only, consultas por proyecto/borrador/digest, migración idempotente, CAS y verificación de referencias. |
| Actualizar | `mason/constitution/governance/store.py`, `ports.py` | Comprobar el informe vigente al validar por la cola; impedir bypass mediante escritura directa de estados validados. |
| Crear | `tests/constitution/test_synthesis.py`, `test_intrinsic_validation.py` | Fixtures sintéticos de selección, organización, bloqueadores, vigencia y persistencia. |
| Crear/actualizar al ejecutar | `docs/constitution/synthesis.md`, `docs/constitution/implementation-status.md`, `docs/constitution/persistence.md`, `AGENTS.md` | Contrato implementado, límites y evidencia real de pruebas. |

## Pasos de ejecución

1. Congelar fixtures y códigos de diagnóstico antes de implementar: revisión aprobada con condición y excepción, valor, contexto no normativo, duplicado, revisión histórica, fuente sin permiso, autoridad desconocida, conflicto crítico y ciclo de precedencia. Definir qué es bloqueo, advertencia o incertidumbre para cada caso.
2. Especificar JSON canónico y digests de composición, contenido de borrador, entradas relevantes e informe. Preservar lectura/round-trip de `ConstitutionDraft` v1; decidir si el informe necesita una versión propia sin cambiar el esquema compartido.
3. Implementar selección y orden estable por tipo/ámbito/referencia, con procedencia exacta y texto literal. Crear borrador `REVIEWABLE` solo si no hay bloqueadores; de lo contrario `BLOCKED`, siempre acompañado de informe. No incluir revisiones ajenas, propuestas, rechazadas o superadas por una hija.
4. Implementar validación reutilizando snapshot, grafo CAI-08, conflictos CAI-09, permisos/lector CAI-03 y política suministrada. Volver a calcular digests pertinentes justo antes de escribir; preservar incertidumbres y casos disputados en el reporte.
5. Añadir migración física `0007`, persistencia atómica y consultas; comprobar rollback, reopen, duplicados, migración v6→v7, aislamiento y recuperación de run. No depender de artefactos en archivos externos para autorizar estados.
6. Integrar el informe con `validate_draft` y sus guardas de commit. Probar CAS y un informe obsoleto por cambio en revisión, fuente, permiso, conflicto o política; una tarea ajena no debe invalidarlo. Mantener explícita la separación entre validación técnica y decisión humana.
7. Documentar una prueba offline por API desde revisiones aprobadas hasta borrador e informe, con al menos un caso bloqueado y otro revisable. Actualizar el estado solo después de ejecutar la suite acumulada con Python 3.13.

## Pruebas y aceptación

- Mismas revisiones, política, configuración y entradas pertinentes producen bytes/digests idénticos; cambiar texto, modalidad, condición, excepción, permiso o política cambia el resultado o lo vuelve obsoleto. La ordenación no altera contenido ni autoridad.
- El borrador revisable conserva literalmente obligaciones y excepciones, distingue valores/contexto y enlaza cada sección a `principle_id`/`revision_id`; una revisión no aprobada o histórica nunca aparece como norma vigente.
- Un conflicto crítico abierto, autoridad desconocida exigida, fuente prohibida, referencia rota o evidencia exigida no verificable impide `validate_draft`. Hallazgos `unknown` no se convierten silenciosamente en `pass`.
- Reporte, composición y borrador sobreviven a reapertura; CAS obsoleto no deja artefactos parciales. Se prueban migración, proyecto cruzado y bypass de validación directa.
- `PYTHONPATH=. .venv/bin/python3 -W error::ResourceWarning -m unittest discover -s tests -t .` y `uv lock --check` pasan sin modelos, red ni nuevas dependencias obligatorias.

## Riesgos y decisiones pendientes

- Resolver autoridad exige una política concreta del proyecto. El plan exige entrada explícita y reporte de `unknown`; no atribuye legitimidad por frecuencia textual ni por aprobación de un candidato.
- El detector CAI-09 es conservador y no demuestra consistencia semántica. El informe debe describir esa limitación y bloquear lo crítico conocido sin afirmar que no existen otros conflictos.
- La validación existente de borradores no tiene reporte. Endurecerla cambia el comportamiento de proyectos gobernados; la migración conserva lectura histórica y exige revalidación antes de una nueva decisión.
- Un proveedor real, `DocumentIR` real, evaluación conductual y autenticación multiusuario quedan fuera. La identidad local de CAI-10 se usa solo dentro de su frontera actual.

**Criterio de terminado:** una API offline produce un borrador trazable y su informe intrínseco reproducible; solo un informe vigente y sin bloqueadores puede pasar a revisión/validación humana. Ningún resultado se presenta como constitución ratificada.

**Resultado:** implementado en `mason/constitution/synthesis/` y migración `0007`; el informe vigente se exige en la validación gobernada. La comprobación sigue siendo intrínseca y conservadora: no demuestra consistencia semántica ni comportamiento del modelo. Ver `docs/constitution/synthesis.md` para uso y límites observados.
