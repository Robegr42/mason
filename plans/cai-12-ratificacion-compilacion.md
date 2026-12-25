# CAI-12 — Versionado, ratificación y compilación de releases

**Estado:** implementado con límites; ver `docs/constitution/releases.md` para el contrato real.

**Fuente:** `MASON_CONSTITUTIONAL_AI_SPEC.md` §5, §10, §12, §14 y §17 (CAI-12).

**Dependencia:** CAI-11 aceptado; reutilizar CAI-02/08/10 para CAS, grafo y decisión humana. Este lote cierra el MVP constitucional local, no la evaluación conductual ni el entrenamiento.

## Objetivo y punto de partida

Convertir un borrador validado de CAI-11 en una **release ratificada, inmutable, versionada y exportable**. Un operador local con rol autorizado podrá revisar el diff, ratificar el digest exacto y reproducir JSON canónico, Markdown, YAML de presentación, grafo y manifiesto sin alterar la IR. Al planificar, el checkout aún no tenía `ConstitutionRelease`, ratificación, puntero activo ni compilador; `parent_release_id` y `READY_FOR_RATIFICATION` en `ConstitutionDraft` eran solo referencias/estados preparatorios. `mason constitution review` existía, pero no `mason run` ni Task API.

## Impacto arquitectónico y contratos

- Definir `ConstitutionRelease` append-only con `release_id`, proyecto, versión semántica **declarada y aprobada por humano**, `parent_release_id`, manifest exacto de revisiones, composición de CAI-11, digest de contenido, digest del informe intrínseco vigente, política/configuración y referencia de ratificación. Congelar también la proyección de relaciones, conflictos/casos referenciados y fuentes necesarias para compilar, con sus digests; los exportadores leerán este snapshot de release, nunca el grafo mutable actual. No aceptar cambio de contenido bajo el mismo ID o versión. La clasificación major/minor/patch y el changelog son decisiones del ratificador apoyadas en diff, no inferencias automáticas fiables.
- Definir `RatificationRecord` append-only con actor/rol local, momento UTC, motivo, digest validado, digest de política, resultado de informe y `expected_revision`. Añadir permiso explícito `ratify` para objetivo `draft` a `GovernancePolicy`; el actor debe tener rol permitido (por ejemplo `ratifier`) y no puede usar `validate_draft` como sustituto. El MVP exige una decisión humana explícita individual; no simula quorum, firmas criptográficas ni autenticación multiusuario, que el mantenedor aplazó.
- `ratify` exige borrador `READY_FOR_RATIFICATION`, informe CAI-11 sin bloqueadores, contenido/insumos relevantes todavía vigentes, decisiones requeridas y política ejecutable presente. Preparar ese estado mediante una transición gobernada explícita desde `VALIDATED`, con CAS y referencia al informe. Una variación tras validar devuelve `STALE_VALIDATION`; un actor sin permiso o una escritura directa no crea release.
- Conservar el contenido de la release como filas inmutables. Modelar `active/superseded/withdrawn` con eventos y un puntero activo versionado por proyecto, separado del objeto. Para el MVP, ratificar activa la release en la misma transacción y marca como superada la anterior; la persona confirma esa acción explícita al ratificar. Retiro y rollback requieren actor/permiso/CAS; rollback reactiva una release histórica válida sin borrar releases ni decisiones. Si un proyecto exige separar ratificación y activación, esa política requerirá un contrato adicional antes de usarla.
- Producir `diff` estructural entre releases o borrador/release: revisiones añadidas/retiradas/cambiadas, texto, tipo, modalidad, condiciones, excepciones, ámbito, autoridad, relaciones, fuentes y casos ligados. Señalar impacto potencial en evaluaciones/datasets; no afirmar compatibilidad semántica a partir de un diff textual.
- Compilar desde la **release persistida y verificada**, con sección y orden aprobados, a `constitution.json` canónico, `constitution.md`, `constitution.yaml` de presentación y `graph.json`. YAML es solo salida de un esquema acotado, sin parser de entrada ni dependencia obligatoria nueva; el implementador debe probar escape/round-trip semántico con un parser independiente o justificar una dependencia directa antes de cambiar `pyproject.toml`/lock. No mezclar texto de fuente, aportaciones privadas o ejemplos en instrucciones normativas. Los targets de prompts con selección/budget corresponden a CAI-19; SFT/DPO a CAI-21.
- Registrar un `ArtifactManifest` canónico con release/config/schema/target, rutas relativas seguras, hash de cada archivo y mapping `principle_id`/`revision_id` → sección y localización. Exportación idempotente para mismos digests, escritura temporal y rename atómico; fallos no publican paquete parcial. Los paquetes públicos omiten decisiones privadas, texto fuente sensible y testimonios salvo permiso explícito de exportación. Indicar `behavioral_evaluation=not_run` y no afirmar alineamiento observado.
- Integrar comandos mínimos bajo `mason constitution` para consultar informe/diff, marcar listo, ratificar y exportar; la API Python conserva los contratos completos. Si la Task API continúa ausente, documentar esa frontera y no crear otra CLI raíz ni un runner YAML paralelo. `dry_run` devuelve vista/diff/reporte sin ratificar ni publicar archivos.

## Operaciones de archivos previstas

| Operación | Ruta orientativa | Responsabilidad |
|---|---|---|
| Crear | `mason/constitution/releases/models.py`, `service.py`, `diff.py` | Release, ratificación, estados operativos y diff estructural. |
| Crear | `mason/constitution/releases/compile.py`, `artifacts.py` | Render canónico/humano/YAML/grafo y manifiesto de hashes sin datos privados por defecto. |
| Actualizar | `mason/constitution/persistence/ports.py`, `sqlite.py`, `migrations/m0008_releases.py`, `migrations/__init__.py` | Releases/decisiones/eventos append-only, puntero activo CAS, migración idempotente y consultas. Confirmar número físico después de CAI-11. |
| Actualizar | `mason/constitution/governance/models.py`, `ports.py`, `store.py`, `cli.py` | Permisos locales para preparar/ratificar/activar/retirar, guardas contra commit directo y comandos Typer integrados. |
| Crear | `tests/constitution/test_releases.py`, `test_release_diff.py`, `test_release_exports.py`, `test_constitution_mvp.py` | Integridad, autorización, compilación y demo offline extremo a extremo. |
| Crear/actualizar al ejecutar | `docs/constitution/releases.md`, `docs/constitution/implementation-status.md`, `docs/constitution/persistence.md`, `AGENTS.md` | Esquemas, uso, límites, demo y evidencia real de pruebas. |

## Pasos de ejecución

1. Congelar el esquema de release/ratificación/manifiesto, el digest de contenido recibido de CAI-11 y reglas de unicidad de ID/versión. Especificar transición gobernada `VALIDATED → READY_FOR_RATIFICATION`, permiso `ratify` y condición `STALE_VALIDATION` antes de editar persistencia. Probar lectura de proyectos/borradores anteriores.
2. Implementar `diff` puramente determinista para revisiones, relaciones, autoridad, fuentes y casos. Requerir versión/changelog/clasificación humana explícitos; presentar advertencias de impacto y nunca autoaprobar una versión por heurística.
3. Añadir migración física posterior a CAI-11 y una transacción de ratificación: releer informe y digests relevantes, verificar rol/política, separación de autor cuando la política la exija y CAS, escribir release+snapshot congelado+registro+evento y actualizar el puntero activo. Rechazar bypass por `EntityBatch.commit`, versión duplicada y referencias históricas.
4. Implementar consultas de historial y eventos para `active`, `superseded`, `withdrawn` y rollback. Las releases previas siguen legibles e idénticas en bytes tras activar otra o volver a una anterior.
5. Crear compiladores deterministas con mapping de revisiones y excepciones. Verificar políticas de publicación por destino antes de renderizar; el paquete público no contiene aportaciones `private`, decisiones internas, contenido fuente no autorizado ni rutas absolutas. Escribir a staging y publicar atómicamente junto a hashes verificables.
6. Añadir API y CLI mínima bajo `mason constitution`. Mantener importación ligera y una demo offline por API/CLI con `FakeProvider` o revisiones sintéticas explícitas; no introducir `mason run` hasta que exista contrato de Task API.
7. Ejecutar el gate MVP del spec: tres fuentes sintéticas diferenciadas (normativa, inspiración, pauta humana), un duplicado, un principio inferido, un conflicto y una excepción; revisión/corrección humana local, informe CAI-11, ratificación manual y exportación JSON/YAML/MD/grafo/manifiesto. Registrar qué se verificó y que la evaluación conductual no se ejecutó.

## Pruebas y aceptación

- Actor sin permiso, borrador no listo, informe con bloqueadores, digest de contenido/política/insumos obsoleto, revisión histórica o CAS fallido no producen release ni evento de ratificación parcial. La validación técnica y la ratificación son operaciones distintas.
- Misma release/configuración produce exactamente los mismos bytes y hashes; excepción, modalidad, ámbito, precedencia y refs sobreviven a JSON/Markdown/YAML/grafo. Diferencia de entradas cambia digest o falla explícitamente. YAML se comprueba con parser independiente y Unicode/caracteres especiales sintéticos.
- `diff` detecta cambios estructurales relevantes y el historial es append-only. Reapertura, migración v7→v8 (o versión resultante), aislamiento por proyecto, activación/retirada y rollback conservan releases históricas intactas.
- Exportar a ruta insegura, sobrescribir paquete con digest distinto, omitir archivo o alterar hash falla sin dejar paquete aparentemente válido. Por defecto no se exportan aportaciones privadas ni fuentes sin permiso.
- La demo MVP completa funciona offline con Python 3.13 y fixtures; `ResourceWarning` es error, `uv lock --check` pasa y la CLI no carga modelos al importar. Se documenta `behavioral_evaluation=not_run`.

## Riesgos y decisiones pendientes

- La identidad local y el rol `ratifier` no autentican a una persona ni prueban legitimidad colectiva. Autenticación multiusuario, quorum y deliberación colectiva permanecen para una fase futura; no bloquear el MVP por ello.
- La política de ratificación del proyecto es una referencia, no un mecanismo ejecutable actual. CAI-12 debe vincularla de forma explícita a reglas locales/versionadas y denegar ratificación si no puede resolverla; nunca asumir autorización por un ID.
- Un reporte intrínseco no demuestra comportamiento del modelo. La evaluación conductual y los prompts presupuestados llegan en CAI-17–20; entrenamiento y datasets en CAI-21/22.
- El objetivo de exportación público requiere una política concreta de redacción y permiso. Ante duda, omitir datos sensibles y conservar detalle solo en auditoría local.

**Criterio de terminado:** una persona con rol local permitido puede ratificar el digest exacto de un borrador validado, recuperar y comparar releases inmutables, y exportar un paquete verificable. El gate MVP offline está reproducido y sus límites declarados.

**Resultado:** implementado en `mason/constitution/releases/` y migración `0008`, con CLI local y prueba sintética de fuentes, revisión, conflicto, ratificación y exportación. La prueba integrada adicional ejecuta `extract_implicit(enabled=True)`, `normalize_project` y `queue_normalization`, y conduce candidatos y sugerencias por revisión humana hasta una release; la CLI `mvp-demo` ofrece el mismo recorrido sintético por etapas. La prueba anterior de conflicto y corrección editorial permanece como cobertura complementaria. `constitution.yaml` usa el subconjunto JSON de YAML 1.2. La exportación pública permanece deshabilitada y la evaluación conductual no se ejecuta; ver `docs/constitution/releases.md`.
