# CORPUS-08 — HTML/XHTML y seguridad

**Estado:** implementado en el worktree `feat/corpus-pipeline` (CORPUS-08; sin commit).

**Fuente:** `CORPUS_PIPELINE_SPEC.md` §3–4, §8, §16 y §18 (lote 08); contratos y serializadores previstos en CORPUS-07.

**Dependencia:** CORPUS-02 a CORPUS-07. Reutilizar `DocumentIR` 1.1, `ExtractorRegistry`, inventario, `SnapshotStore`, calidad, serializadores de revisión y recorrido de corpus que existan realmente al comenzar. No asumir que el plan 07 ya está implementado.

**Resultado esperado:** extracción local HTML/XHTML a bloques IR en orden, con texto visible y estructura preservados, diagnósticos de documentos rotos o incompletos y política explícita de navegación/ruido. No se ejecutan scripts ni se hacen llamadas de red.

## Objetivo y estado real

Hoy el inventario clasifica HTML UTF-8 como `text` y no tiene preflight HTML. Solo `.xml` recibe preflight XML; no hay extractor HTML/XHTML ni política de artículo web. `PlaintextExtractor` incorporaría etiquetas como texto de una hoja. El pipeline sigue limitado a TXT; los serializadores multibloque pertenecen al plan 07. El modelo `Block` ya permite árbol, localizadores y atributos, pero no define vocabulario HTML ni semántica de visibilidad. No hay autenticación multiusuario ni sandbox de navegador; este lote parsea bytes locales como datos, sin browser o red.

## Impacto arquitectónico y operaciones de archivos

| Operación | Ruta orientativa | Responsabilidad |
|---|---|---|
| Crear | `mason/data/extractors/html.py` | Adaptador de parser DOM, cuotas, sanitización de contenido visible, estructura y diagnósticos. |
| Actualizar | `mason/data/ingestion/scanner.py`, `mason/data/registry.py`, servicio de `mason/data/pipelines/` | Selección explícita de `.html`/`.htm`/`.xhtml`, preflight y dispatch sin segundo runner. |
| Actualizar si se decide | `pyproject.toml`, `uv.lock` | Declarar directamente parser HTML tolerante/XHTML seguro seleccionado después de evaluar fixtures, licencia y Python 3.13. |
| Reutilizar/ajustar | `mason/data/exporters/document.py` del lote 07 | Renderizar el mismo IR por revisión; no parsear HTML por segunda vez en exportadores. |
| Crear | `tests/data/test_html.py`, `docs/data/html.md` | Fixtures de libro y artículo, HTML roto, seguridad, cobertura y diferencias de política. |
| Actualizar | `docs/data/pipeline-txt.md` o documentación del flujo general, `AGENTS.md` | Estado real, permisos, compatibilidad y límites del formato. |

## Contrato que se fija al implementar

- **Selección.** Distinguir formato solicitado de admisibilidad binaria/textual del inventario. Extensión y preflight orientan el parser, pero no conceden confianza, permiso ni calidad. Un XHTML malformado no se transforma silenciosamente en HTML tolerante sin diagnóstico y política explícita.
- **Parser seguro.** Evaluar parser DOM tolerante para HTML roto y parser XML con DTD, entidades externas y red desactivadas para XHTML. Fijar límites de bytes, nodos, profundidad, atributos, entidades y salida; denegar recursos remotos, scripts, CSS ejecutable, iframes y cualquier evaluación de contenido. Si el aislamiento disponible no resiste una clase de entradas, documentarlo y rechazar esas entradas.
- **Texto y estructura.** Preservar orden de lectura de títulos, párrafos, listas, tablas, citas, código, notas y enlaces. `script`, `style`, `template`, controles de UI y elementos de navegación excluidos por política producen diagnósticos/conteos; no eliminar texto de libro por una heurística de artículo web. Entidades se decodifican de forma determinista; `pre`/`code` conservan espacios y saltos; texto invisible incierto se marca para revisión, no se declara ausente con certeza.
- **Perfiles.** Perfil `document` conservador por defecto; perfil `article` opt-in para suprimir navegación/ruido con reglas versionadas y evidencia local. La política no utiliza una URL ni ejecuta red. Decidir tratamiento de `hidden`, `aria-hidden`, CSS inline y nav repetida con fixtures; no inferir que toda repetición es ruido.
- **IR y procedencia.** Construir `Block`/`Provenance` con localizadores deterministas del árbol o recurso y `kind` compartidos con 07. IDs estables en la misma entrada/configuración; cambios de política/texto/orden implican revisión nueva. Mantener hash de bytes originales, digest de hojas y snapshot por separado; no mapear offsets de spans a HTML crudo ni a la vista TXT/Markdown.
- **Permisos y salida.** Reutilizar `SourceRecord`, `SnapshotStore`, calidad y gate de entrenamiento. Un DOM legible no habilita entrenamiento, autoridad ni transmisión remota. Las vistas TXT/Markdown del lote 07 leen el IR exacto; el verificador del run debe comprobar texto y digest de la vista declarada. No alterar runs TXT antiguos.

## Pasos de ejecución

1. **[x] 08.1 — Cerrar política y parser.** Comparar parser(es) candidatos con fixtures HTML roto/XHTML, entidades, scripts, malicia de entidades y límites. Definir perfil `document` y perfil opt-in `article`, reglas de visibilidad y elementos excluidos, versión y diagnósticos antes de escribir el adaptador.
2. **[x] 08.2 — Preflight y cuotas.** Incorporar selección HTML/XHTML local bajo la raíz autorizada, verificar fuente/hash y aplicar límites antes y durante parseo. XHTML usa preflight XML endurecido; ninguna URL externa se abre. Distinguir fallo técnico de documento ilegible o parcial.
3. **[x] 08.3 — DOM a DocumentIR.** Mapear nodos estructurales a árbol de bloques compartido con 07; preservar espacios en `pre`/`code`, orden de tabla, títulos y párrafos, texto de enlace y notas. Evitar duplicación de texto padre/hijos y registrar nodos descartados, desconocidos o ambiguos.
4. **[x] 08.4 — Políticas de contenido.** Implementar perfil conservador y opción de artículo en el mismo extractor/servicio, con reglas y config digest versionados. No aplicar limpieza global que quite prólogos, bibliografía o texto de libro. Los casos ambiguos pasan a revisión.
5. **[x] 08.5 — Integración y verificación.** Registrar extractor, almacenar snapshots inmutables, usar calidad y exportadores por revisión existentes; ampliar flujo de corpus solo con verificación multibloque y permisos. Mantener compatibilidad de manifiestos y del recorrido TXT.
6. **[x] 08.6 — Documentación y regresión.** Documentar dependencia elegida, límites de seguridad, exclusiones, observabilidad y comportamiento sin red; ejecutar pruebas de datos y comprobaciones de import/lock/diff.

## Estrategia de pruebas y aceptación

- Fixture de capítulo de libro con prólogo, títulos, párrafos, lista, tabla, código y notas: el perfil conservador conserva contenido y orden. Fixture de artículo con menú/script/style/nav duplicada: no incorpora código, controles UI ni navegación repetida a la vista opt-in; no duplica texto entre padres e hijos.
- HTML roto y entidades válidas producen texto o diagnóstico medible; XHTML con DTD/entidad externa, `file:`/HTTP, `iframe`, `script`, recursos embebidos y documentos excedidos no leen archivos ni usan red. Pruebas instrumentan la ausencia de llamadas a fetch/ejecución.
- Espacios de código, CJK/RTL/emoji y enlaces de texto visible sobreviven; URL de destino no se introduce como contenido textual ni como autorización. Unknown/oculto ambiguo queda diagnosticado.
- Snapshot, hashes, revisión, spans, serializadores TXT/Markdown y verificador multibloque pasan roundtrip; una política `article` distinta produce identidad/configuración distinta. `training_corpus` sigue exigiendo permiso y split, y runs TXT anteriores siguen verificables.
- Ejecutar `unittest discover -s tests/data` con Python 3.13 y PyYAML, pruebas enfocadas de seguridad/recursos, importación ligera, `uv lock --check --offline` cuando cambien dependencias y `git diff --check`. No usar OCR, red, browser, modelos ni suite Constitution completa.

## Riesgos y decisiones abiertas

- Seleccionar parser HTML tolerante y parser XHTML seguro con límites verificables. La biblioteca estándar puede no satisfacer recuperación de HTML roto y DOM requeridos; no prometer seguridad solo por usarla ni instalar una dependencia transitiva sin declarar.
- Definir si XHTML se trata estrictamente como XML o admite fallback con diagnóstico. La opción por defecto debe preservar fidelidad y no ejecutar entidades externas.
- La visibilidad calculada con CSS externo no se conoce offline; no afirmar equivalencia con un navegador ni descargar CSS. Reglas locales conservadoras y abstención para casos inciertos.
- La política de artículo puede perder contenido editorial o normativo. Mantener perfil de documento como base y registrar cada exclusión sin texto sensible; un consumidor constitucional no debe heredar filtrado de artículo por mera existencia de la vista.
- EPUB (lote 09) reutilizará este extractor para recursos XHTML, pero ZIP, spine, DRM y orden de lectura de EPUB quedan fuera de 08.

## Criterio de terminado

CORPUS-08 termina cuando HTML y XHTML locales admitidos producen `DocumentIR` revisionado y exportable con orden, texto y diagnósticos verificables; un capítulo de libro no pierde contenido por la política de artículo y una página web no incorpora scripts, controles o navegación a la vista seleccionada. Se comprueba que no hay red, ejecución, OCR ni concesión implícita de permisos.

## Evidencia de ejecución

Implementado en `feat/corpus-pipeline` sin commit:

- **Dependencia/parser:** sin cambios en `pyproject.toml` ni `uv.lock`. HTML usa `html.parser` de la biblioteca estándar con árbol acotado y cierre implícito controlado; XHTML usa `xml.parsers.expat` estricto con DTD/entidades/notaciones/externas prohibidas. Se descartaron `lxml` (sin rueda Python 3.13 en la caché offline y ausente del lock) y `tinyhtml5` (puro y MIT, pero añade dos dependencias directas/transitivas y exige rehacer el lock offline); los fixtures de HTML roto, entidades, scripts, XHTML hostil y límites quedan cubiertos por la opción estándar. Detalle y límites en `docs/data/html.md`. Import perezoso de `html.parser`/`expat`; `import mason.data` no carga `lxml`, `tinyhtml5`, `markdown_it`, `yaml`, modelos ni CLI.
- **Código:** `mason/data/extractors/html.py` (`HtmlExtractor`, `XhtmlExtractor`), cambios en `mason/data/config.py` (`HtmlExtractionConfig`, formatos `html`/`xhtml`, digest efectivo compatible), `mason/data/ingestion/scanner.py` (preflight XML para `.xhtml` y extensión textual HTML/XHTML), `mason/data/pipeline` (`mason/data/pipelines/txt.py`: enrutado, registro, extractores `html`/`xhtml`/`mixed`), `mason/data/reports/manifests.py`, `mason/data/extractors/__init__.py` y `mason/data/__init__.py`.
- **Contrato:** `DocumentIR` 1.1 con kinds compartidos con 07, localizadores `html:...`, perfil `document` conservador y `article` opt-in versionados, límites de bytes/nodos/profundidad/atributos/caracteres por atributo/entidades/salida/enlaces, destinos saneados, diagnósticos sin texto fuente ni URLs, exclusión explícita de scripts/estilos/templates/recursos/controles/ocultos y aviso de visibilidad ambigua. Reutiliza `SnapshotStore`, normalización/calidad, exportadores TXT/Markdown y verificación multibloque; `.xhtml` malformado/DTD se rechaza sin fallback a HTML tolerante; runs TXT/Markdown históricos sin cambios de esquema ni digest.
- **Pruebas:** `tests/data/test_html.py` (9 pruebas): capítulo de libro con orden/estructura/código/tabla/notas/enlaces y vistas desde snapshot, span exacto, artículo opt-in sin navegación/ruido, HTML roto/entidades/visibilidad ambigua/parcialidad, seguridad sin red/ejecución/lectura de archivos, XHTML estricto con DTD/entidades/malformado y sin fallback, límites, configuración/digest, integración de pipeline/permisos/splits/JSONL/vistas/verificación y alteración detectada, import ligero.
- **Verificación:** `python3.13 -m unittest discover -s tests/data -v` con Python 3.13.12 y caché de PyYAML/markdown-it-py → **80 pruebas OK** (71 previas + 9 nuevas); `uv lock --check --offline` OK; `git diff --check` sin errores; composición de imports ligera sin `torch`/`transformers`/`peft`/`mason.cli`/`mason.constitution`/parsers opcionales. No se ejecutó la suite Constitution, OCR, modelos, red ni descargas de pesos.
- **Límites/decisiones abiertas:** parser HTML no es navegador ni HTML5 completo (sin agencia de adopción/foster parenting/CSS externo); perfil `article` puede perder contenido editorial si se aplica fuera de su propósito y no debe heredarse a Constitution por existencia de la vista; no hay EPUB/ZIP/spine (CORPUS-09), MathML semántico, OCR, modelos, CLI de datos ni autenticación multiusuario.
