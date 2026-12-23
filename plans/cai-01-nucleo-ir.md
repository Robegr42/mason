# CAI-01 — Núcleo del IR constitucional

**Estado:** ejecutado (22 de diciembre de 2026)

**Fuente:** `MASON_CONSTITUTIONAL_AI_SPEC.md`, §3.1, §4–5, §16–17

**Dependencia:** CAI-00 completado; aplicar `docs/constitution/adr/0001-constitutional-integration.md` y el mapa de integración

**Resultado esperado:** entidades y esquemas tipados con serialización canónica, validaciones y digest estable, utilizables offline y sin importar librerías de modelos.

## Objetivo

Crear el núcleo de dominio mínimo para representar proyectos, candidatos, revisiones de principios, relaciones, conflictos, decisiones, borradores y diagnósticos, apoyado en contratos neutrales compartidos para fuentes, revisiones documentales, evidencias y permisos. Proveer validación y round-trip de datos, sin construir todavía persistencia, extracción, revisión interactiva, ratificación, proveedor LLM ni CLI nueva.

## Impacto arquitectónico y operaciones de archivos

CAI-00 decidió `mason/constitution` para el dominio y `mason/contracts` para valores compartidos, con `dataclasses`, validación explícita y solo biblioteca estándar. Distribución inicial recomendada:

| Operación | Ruta orientativa | Responsabilidad |
|---|---|---|
| Crear | `mason/contracts/__init__.py` y módulos mínimos | `SourceRecord`, `DocumentRevision`, `EvidenceSpan`, `SourcePermission` y utilidades comunes de JSON canónico/digest, sin imports hacia los subsistemas. |
| Crear | `mason/constitution/__init__.py` | Exportar solo tipos/funciones públicos estables; import sin efectos secundarios. |
| Crear | `mason/constitution/core/models.py` | Entidades inmutables o con semántica de revisión explícita; enums/valores controlados. |
| Crear | `mason/constitution/core/validation.py` | Invariantes, estados, referencias dentro de un snapshot y errores tipados. |
| Crear | `mason/constitution/core/serialization.py` | Schema versionado, JSON canónico UTF-8 y digest SHA-256. |
| Crear | `mason/constitution/core/diagnostics.py` | Códigos y contexto de error sin datos sensibles innecesarios. |
| Crear | `tests/constitution/test_core.py`, `tests/contracts/test_contracts.py` y fixtures sintéticos | Pruebas `unittest` de round-trip, casos inválidos, referencias, digest e import liviano. |
| Actualizar | Documentación de esquema y `docs/constitution/implementation-status.md` | Contrato elegido, límites y evidencia de pruebas. |

Los nombres de archivos interiores son una guía: evitar módulos vacíos o innecesarios. La dirección de imports es `mason.constitution -> mason.contracts -> stdlib`; `mason.contracts` no importa `mason.data` ni `mason.constitution`. No cambiar `mason/cli.py`, `pyproject.toml` ni `uv.lock` en este lote.

## Contrato mínimo que debe quedar decidido y codificado

- `ConstitutionProject`: identidad, propósito, perfil general/dominio/híbrido, ámbito, idiomas y referencias a política versionada. No imponer valores o autoridad moral predeterminados.
- `SourceRecord`, `DocumentRevision`, `EvidenceSpan` y `SourcePermission` en `mason.contracts`: referencias compatibles con el futuro registro de curaduría, revisión exacta, documento/hash, bloque y offsets Unicode, finalidad y permiso de procesamiento remoto separado. CAI-01 valida estructura y consistencia local; CAI-03 resolverá texto y comprobará el excerpt contra el DocumentIR real. La autoridad normativa pertenece solo a `mason.constitution`. No duplicar un parser documental.
- `Candidate`: propuesta identificable con origen y estado, separada de una norma aprobada.
- `PrincipleRevision`: identidad conceptual estable independiente de la etiqueta; revisión inmutable con texto, razón, tipo, modalidad, ámbito, condiciones, excepciones, procedencia y estados de revisión/deliberación. Una corrección produce nueva revisión; no altera la anterior.
- `Relation` y `ConflictRecord`: extremos referidos por revisiones exactas y estado explícito; registrar incertidumbre y resolución como datos, sin resolver automáticamente.
- `ReviewDecision`: actor/rol, instante UTC, objetivo y revisión esperada, acción y justificación. Solo modelar el evento; autorización y escritura transaccional son de CAI-02/10.
- `ConstitutionDraft`: manifiesto de revisiones seleccionadas, política referenciada y estado. No tratarlo como release ratificada.
- `Diagnostic`: código estable, mensaje y referencias seguras para errores o advertencias.

Definir schema_version y reglas de campos obligatorios/opcionales, IDs, enums, nulos, orden y referencias. Evitar `Any` en campos normativos. Decidir cuáles referencias externas se validan estructuralmente y cuáles solo pueden resolverse con repositorio; nunca declarar verificado lo que no se ha resuelto.

## Pasos de ejecución

1. Aplicar el ADR y el mapa de CAI-00. Revisar otra vez las fronteras de `SourceRecord`, `DocumentRevision`, `EvidenceSpan` y permisos en `CORPUS_PIPELINE_SPEC.md` §3.3; fijar una sola representación de referencias compatible con ambos subsistemas.
2. Definir el esquema v1 del núcleo y contratos compartidos con `dataclasses`, enums y validación explícita de stdlib. Documentar identidad frente a revisión, estados permitidos, tipo frente a modalidad, orden de listas semánticas, refs obligatorias y tratamiento de campos desconocidos. Mantener fuera del lote entidades posteriores como preferencias, evaluaciones, releases y almacenamiento, salvo referencias mínimas indispensables.
3. Implementar tipos y validadores puros. Rechazar valores inválidos, transiciones imposibles cuando se evalúe una transición, revisiones padre incoherentes y refs internas inexistentes dentro de un snapshot. La validación de permisos, autoridad y anclaje textual exacto queda pendiente de sus servicios respectivos.
4. Implementar JSON canónico compartido según ADR-0001: claves ordenadas por punto de código, separadores compactos, `ensure_ascii=False`, bytes UTF-8, `schema_version` incluido y SHA-256 hexadecimal minúscula. Preservar texto y orden de listas semánticas; no aplicar NFC ni otras transformaciones Unicode durante la serialización. Rechazar `NaN`, infinitos y tipos no admitidos. Documentar formato de timestamps semánticos; excluir del digest solo campos derivados explícitos, nunca decisiones o revisiones con significado.
5. Implementar lectura/escritura de objetos a JSON con `schema_version` y validación de entrada. Versiones desconocidas deben fallar de forma explícita; no aceptar silenciosamente campos que cambien significado.
6. Añadir fixtures sintéticos y pruebas `unittest` para proyecto, fuente, revisión documental, span, permiso, candidato, principio con condición y excepción, relación, conflicto, decisión y draft. Ejecutar con Python 3.13. Actualizar documentación y estado del lote con resultados reales.

## Estrategia de pruebas y aceptación

- Round-trip de todos los tipos de `mason.contracts` y del núcleo conserva contenido y versión de schema. Igual contenido produce mismos bytes canónicos y mismo SHA-256, incluso si el orden de claves de entrada difiere; cambio semántico o de orden de lista semántica produce digest distinto. Texto Unicode diferente no se normaliza silenciosamente.
- Rechazar tipo/modalidad/estado inválido, ID o timestamp mal formado, offsets invertidos, refs internas inexistentes y relaciones que apuntan a una revisión equivocada. Un campo desconocido de una versión conocida sigue la política documentada.
- Probar identidad estable con dos revisiones y relación de linaje; editar texto no muta la revisión anterior. Etiquetas legibles y orden visual no definen identidad.
- Probar que `Candidate` y `Draft` nunca se serializan como aprobaciones o releases. La validación distingue referencia estructuralmente válida de evidencia textual aún no verificada.
- Importar `mason.constitution` en proceso CPU sin red, carga de pesos ni inicialización de `transformers`, `torch`, `peft`, `unsloth` o `llama_cpp`. Si el paquete base no puede instalarse livianamente por el `pyproject.toml` vigente, probar el import en el entorno disponible y documentar ese límite por separado.
- Ejecutar `unittest` con Python 3.13 y repetir el baseline de CAI-00 que sea posible sin instalar dependencias pesadas. Registrar comandos y resultados; la CLI sigue bloqueada en el entorno actual por ausencia de `typer`, no por este lote.

## Riesgos y decisiones abiertas

- ADR-0001 eligió stdlib/dataclasses y `unittest` para CAI-01; no añadir dependencias, YAML, Task API ni CLI en este lote.
- El schema del corpus aún no está implementado. Evitar crear dos identidades de fuente incompatibles; usar referencias mínimas y pruebas de compatibilidad con fixture pactado, revisables en CAI-03.
- La política real de autoridad y ratificación es configurable y humana. El núcleo puede representarla o referenciarla, pero no asignarla por defecto ni ejecutar decisiones.
- Persistencia, CAS, aislamiento entre proyectos, migraciones y `RunStore` son CAI-02. CAI-01 solo asegura que sus objetos y bytes canónicos puedan almacenarse después.

## Criterio de terminado

Se acepta CAI-01 cuando existe un núcleo importable, el schema está documentado, todos los casos de aceptación pasan y la documentación distingue sus validaciones de las verificaciones que requieren CAI-02/03. No se considera construida ni ratificada una constitución en este lote.

## Evidencia de ejecución

- Implementado `mason/contracts/` (`errors.py`, `canonical.py`, `validation.py`, `models.py`, `__init__.py`): `SourcePermission`, `SourceRecord`, `DocumentRevision`, `EvidenceSpan`, enums asociados, JSON canónico UTF-8, parser estricto y SHA-256 compartidos. Sin imports hacia `mason.constitution`, `mason.data` ni la CLI.
- Implementado `mason/constitution/core/` (`diagnostics.py`, `fields.py`, `models.py`, `validation.py`, `serialization.py`) y `mason/constitution/__init__.py`: entidades inmutables, validación local con diagnósticos, validación de snapshot y referencias internas, transiciones de candidato/conflicto/borrador, linaje de revisiones, JSON versionado y digest.
- Documentación del contrato: `docs/constitution/core-schema-v1.md`; estado actualizado en `docs/constitution/implementation-status.md`.
- Pruebas `unittest`: `tests/contracts/test_contracts.py`, `tests/constitution/test_core.py` y fixtures sintéticos en `tests/contracts/fixtures.py` y `tests/constitution/fixtures.py`.
- Comando y resultado: `PYTHONPATH=. <python3.13> -m unittest discover -s tests -t . -v` → 36 pruebas, todas OK, con CPython 3.13.12.
- Verificado: round-trip de todos los tipos; rechazo de tipos/enums/estados/IDs/timestamps/hashes/offsets inválidos, campos desconocidos/faltantes, versiones desconocidas y JSON ambiguo; referencias internas inexistentes y revisiones incoherentes o con ciclos; digest estable y sensible a cambios semánticos y orden de listas; preservación exacta de texto Unicode sin normalización; `Candidate`/`ConstitutionDraft` sin estados ni campos de release; importación en subproceso con red bloqueada y sin módulos pesados/CLI.
- Alcance respetado: no se modificaron `mason/cli.py`, `pyproject.toml` ni `uv.lock`; no se añadieron dependencias, CLI, YAML, persistencia, proveedores ni Task API. La verificación textual de evidencias contra `DocumentIR` sigue reservada a CAI-03.

