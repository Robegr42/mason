# CORPUS-19 — Tablas, notas y ecuaciones recuperables

**Estado:** perfil textual conservador implementado; ver `docs/data/pdf-elements.md`. **Base del plan:** `feat/corpus-pipeline` en `602735f`; CORPUS-17/18 estaban implementados localmente. **Fuentes:** `CORPUS_PIPELINE_SPEC.md` §6.4 y lote 19, `docs/data/pdf-layout.md`, `docs/data/pdf-structure.md`, `docs/data/document-ir.md`.

## Objetivo y contratos existentes

Conservar relaciones de fila/celda, notas, captions y fórmulas **textuales o marcadas** solo cuando su estructura pueda verificarse. Hoy el PDF opt-in entrega `pdf_line` con cajas de ancho **estimado** y CORPUS-18 agrupa líneas en `paragraph`; no detecta regiones especializadas. `Block` ya admite árboles, cajas y procedencia; TXT/Markdown ya renderizan `table` → `table_row` → `table_cell`, pero ese contrato se usa en HTML/ODT/DOCX, no en PDF. DOCX captura referencias de notas, HTML conserva algunas notas, mientras MathML/OMML y MathML de ODT carecen de recuperación semántica implementada. Nada de esto autoriza reconstruir texto desde imágenes.

## Impacto arquitectónico y operaciones previstas

| Operación | Archivos/módulos | Contrato |
|---|---|---|
| Crear | `mason/data/extractors/pdf_elements.py` | Proyección acotada de líneas de CORPUS-17 a candidatos de tabla, nota/caption y fórmula textual; decisión `verified`/`uncertain`/`unsupported` con evidencia por línea/caja. |
| Actualizar | `mason/data/extractors/pdf.py`, `mason/data/normalization/pdf_structure.py` | Insertar clasificación **antes** de la unión de párrafos; CORPUS-18 procesa solo líneas de prosa no consumidas. Mantener cada tramo una vez y abstenerse cuando haya conflicto. |
| Actualizar | `mason/data/config.py`, `mason/data/pipelines/txt.py`, `mason/data/reports/` | Opción PDF opt-in versionada, cuotas y diagnóstico/cobertura; no cambia el modo heredado. `verify_run` valida linaje y referencias, no veracidad semántica. |
| Revisar | `mason/data/document.py`, `mason/data/exporters/document.py`, `mason/data/normalization/rules.py`, `mason/data/quality/` | Reutilizar tipos existentes, proteger fórmulas/tablas de reglas de prosa, evitar doble renderizado, informar estructura incierta separada de cobertura textual. |
| Extender solo con texto exacto disponible | `mason/data/extractors/{docx,html,odt}.py` y EPUB vía HTML existente | OMML/MathML local con namespaces conocidos, lectura acotada de tokens textuales/markup soportado; sin traducir a LaTeX, ejecutar recursos ni acceder a red. Si no hay representación inequívoca, diagnóstico y contenido no inventado. |
| Crear/actualizar | `tests/data/test_pdf_elements.py`, tests de formatos/vistas/pipeline, `docs/data/pdf-elements.md`, `AGENTS.md` | Fixtures sintéticos y negativos, compatibilidad, permisos, snapshots y límites. |

## Contrato propuesto

1. `pdf.elements` estará apagado por defecto y requerirá `pdf.layout`. No cambiará revisiones, vistas ni gates de CORPUS-12 a 18 cuando esté apagado. Si `pdf.structure` está activo, la clasificación de elementos precede a la unión de párrafos. Un fallback o recuperación CID sin geometría alineada conserva la abstención de CORPUS-17.
2. Una tabla requiere al menos dos filas y dos columnas con celdas en posiciones distintas, bandas y comienzos de columna repetidos, separación suficiente, ausencia de solapamiento ambiguo y correspondencia exacta con líneas fuente. Los valores textuales pueden repetirse. Los anchos estimados de CORPUS-17 son **señales**, no prueba de celda: validar con eventos/posiciones más finos del motor elegido o abstenerse. `table_row` tiene `column_count`; `table_cell` tiene índice de columna y procedencia exacta. Celdas fusionadas, encabezados y bordes solo se marcan si hay evidencia estructural explícita; no se inventan vacíos para rellenar una cuadrícula dudosa.
3. Una nota o caption necesita marcador explícito o anclaje espacial inequívoco más proximidad/secuencia. Mantener referencia y bloque `footnote`/`caption` separados, con vínculo por IDs/localizadores. Si hay dos destinos posibles, conservar líneas como texto protegido y `PDF_ELEMENT_UNCERTAIN`, sin intercalarlas en el párrafo.
4. Las fórmulas con texto recuperable conservan la cadena original en `equation`/`math` protegido, con procedencia y tipo de representación. Leer OMML/MathML solo desde partes locales ya autorizadas, con límites de profundidad/nodos/entidades y un subconjunto de tokens textuales documentado; conservar markup o diagnosticar lo no soportado, nunca afirmar equivalencia matemática automática. Una fórmula solo en imagen queda sin texto inventado y aplica la política vigente de pérdida/parcialidad.
5. Los candidatos inciertos quedan fuera de `table`/`equation` ratificados: se conservan líneas/snapshot y diagnóstico con razones, hashes y conteos, sin texto íntegro en reportes. Una clasificación estructural no da permiso de entrenamiento ni autoridad normativa.

## Pasos ordenados

1. Congelar fixtures de tabla 2×2, tabla con encabezado, texto en columnas sin tabla, celdas fusionadas ambiguas, nota/caption con y sin anclaje, fórmula textual, MathML/OMML local y fórmula de imagen. Medir si la geometría actual diferencia positivos y negativos; ampliar evidencia del visitante antes de clasificar si falta precisión.
2. Fijar el contrato de consumo único de líneas y la secuencia `layout → elementos → párrafos`; definir IDs, cajas, vínculos y diagnóstico de abstención sin segundo parser PDF ni árbol duplicado.
3. Implementar tablas verificadas, luego notas/captions y fórmulas textuales; cada familia tendrá límites, razón de incertidumbre y regresión negativa antes de habilitar la siguiente.
4. Integrar markup matemático local en extractores existentes únicamente para el subconjunto verificable, con pruebas de seguridad XML/ZIP y sin nuevos motores por defecto.
5. Versionar configuración, cobertura, snapshots y vistas; comprobar `verify_run`, permisos, parcialidad, linaje de CORPUS-15/16 y compatibilidad con CORPUS-17/18 apagados.

## Pruebas y aceptación

- Tabla de fixture conserva fila/columna en DocumentIR y vistas TXT/Markdown; dos columnas de prosa no se convierten en tabla. Cada texto aparece exactamente una vez.
- Nota/caption inequívoca se vincula sin mezclarse con cuerpo; caso ambiguo se abstiene. Fórmula textual y MathML/OMML soportado conservan texto/marcado verificable; imagen sola no genera fórmula ni pasa el gate de parcialidad.
- Documentos parciales no entran a entrenamiento por el mero hecho de tener una tabla legible. Snapshot roundtrip, hashes, procedencia, `verify_run` y ausencia de texto sensible en diagnósticos se mantienen.
- Pruebas enfocadas y suite `tests/data` con Python 3.13, `uv lock --check --offline` si cambia dependencia, `git diff --check`; sin red, OCR, visión, pesos ni llamadas pagas.

## Riesgos y decisiones al implementar

- **Precisión geométrica:** los anchos estimados de CORPUS-17 no bastan para tablas con celdas fusionadas o columnas estrechas; decidir mediante fixtures si se necesita evidencia adicional de `pypdf` o un adaptador opcional local. No fijar dependencia nueva sin demostrar mejora.
- **Alcance de marcado:** OMML/MathML son de los formatos estructurados, no un permiso para reinterpretar cualquier PDF. Precisar el subconjunto textual y el modo de conservar el markup antes de tocar APIs públicas.
- **Ambigüedad semántica:** una cuadrícula visual, superíndice o número de nota no prueba por sí solo relaciones. Conservar texto y abstenerse es resultado válido; la cobertura estructural se mide aparte de caracteres extraídos.

## Resultado del incremento

El checkout implementa `pdf.elements` con la política `pdf-elements-1` y cobertura 1.6. La evidencia geométrica actual no distinguió de forma segura celdas visuales de columnas de prosa; por ello, la implementación exige separadores `|` literales y filas alineadas, y no asigna encabezados, spans ni bordes. Los captions y notas necesitan una referencia textual en la misma página; `$$...$$` solo conserva fórmula PDF literal. MathML/OMML se limita a secuencias de tokens y se abstiene en estructuras matemáticas complejas. La decisión de ampliar estos subconjuntos queda abierta a fixtures autorizados con evidencia verificable. El contrato ejecutado y sus límites están en `docs/data/pdf-elements.md`.
