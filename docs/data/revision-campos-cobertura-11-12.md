# Revisión de CORPUS-11/12: selección de campos y cobertura PDF

**Fecha:** 2026-12-29. **Estado:** revisión técnica y correcciones posteriores; no calibra umbrales con un corpus humano. Se basa en el checkout `feat/corpus-pipeline`, `CORPUS_PIPELINE_SPEC.md` y fixtures sintéticos. CORPUS-08 a 12 ya están publicados en la rama; las correcciones descritas aquí están en el checkout actual.

## Conclusión operativa

- **CORPUS-11:** mantener **un documento por archivo** y un split para todo el archivo, coherente con `SourceRecord` y el pipeline actual. No presentar filas CSV/JSON como ejemplos independientes. La selección XML ahora usa `fields-2` seguro por defecto: texto directo y coincidencia exacta por namespace; el comportamiento anterior queda como `fields-1` explícito.
- **CORPUS-12:** conservar el gate binario y conservador: página material sin texto ⇒ revisión parcial; PDF mixto rechazado por defecto y nunca entrenado aun con `allow_partial_documents`. La política `pdf-basic-coverage-1.1` cuenta imágenes solo cuando se observa su uso; no fijar un porcentaje numérico de cobertura a partir de los fixtures actuales.

## Hallazgos verificables

| Prioridad | Evidencia del checkout / reproducción | Impacto | Acción recomendada |
|---|---|---|---|
| Alta, resuelta en `fields-2` | `fields-1` usaba `element.itertext()`: seleccionar `book/body` incluía `<private>SECRET</private>`. | La ruta a un padre podía sobreincluir datos. | `fields-2` extrae texto directo por defecto; `include_descendants: true` exige opt-in por campo. `fields-1` conserva su semántica solo con perfil explícito. |
| Alta, resuelta en `fields-2` | `fields-1` comparaba `_local(tag)` y podía incluir `b:book/b:title` al seleccionar `a:book/a:title`. | Se podía seleccionar otro namespace. | `fields-2` exige prefijos ligados a URIs exactas; nombres sin prefijo coinciden solo con ausencia de namespace. Raíz y rutas usan la misma regla. |
| Media | `RecordsExtractionConfig.fields` es una lista común para JSON, JSONL, CSV y TSV en un mismo run; `RecordsExtractor` exige esos campos en cada registro. El pipeline crea un `SourceRecord`/`document_id` por archivo. | Es compatible con la arquitectura actual, pero no modela permisos/splits ni identidad por fila; esquemas distintos requieren runs separados. | Mantener un archivo como unidad de permiso/split y documentarlo; un documento por fila necesitaría IDs, manifiestos y grupos nuevos. Para formatos con campos divergentes, usar runs separados hasta aprobar config por formato. |
| Alta, resuelta en política 1.1 | `PdfExtractor._page_evidence()` marcaba `has_images=True` por una imagen declarada en `/Resources/XObject` aunque ningún `Do` la usara. | Falso positivo de cobertura material. | Ahora exige uso observado de imagen inline o XObject `/Image`; un `Do` no resoluble o Form no inspeccionado produce `uncertain`. La prueba cubre recurso no usado y uso real. |
| Media | `PDF_COVERAGE.complete` se basa en presencia de algún carácter utilizable por página y ausencia de páginas materiales sin texto. `evaluate_quality()` separadamente pone U+FFFD en abstención/bloqueo y PUA en revisión. | Cobertura estructural no prueba Unicode ni orden correctos; `complete` puede convivir con calidad de extracción dudosa. | Mantener nombres y decisiones separados; no convertir `complete` en permiso de entrenamiento. Incorporar resultados de calidad y del futuro diagnóstico CID al reporte de selección, sin cambiar el significado de cobertura. |

## Pruebas de revisión y calibración pendiente

La reproducción inicial obtuvo `image_only` tanto para la imagen declarada sin uso como para la dibujada; `fields-1` incluyó descendientes y coincidencias de namespaces distintos. Tras la corrección, las pruebas de regresión comprueban `empty` para el recurso no usado, `image_only` para el dibujado, `uncertain` para un `Do` no resoluble y selección XML exacta en `fields-2`. La suite previa a la corrección pasó 116 pruebas en Python 3.13.

**Verificación posterior:** `tests/data` pasa 118 pruebas con Python 3.13.12 y dependencias en caché (`uv --offline`); el lock offline y `git diff --check` pasan. La suite monolítica `tests/` superó 15 minutos en pruebas de inferencia constitucional con espera en `SQLiteStore._transaction`/`COMMIT`. Para cubrirla, se ejecutaron módulos por separado: 43 módulos pasaron en la primera pasada; los restantes se repitieron con Typer disponible y `uv --offline`, y la última prueba de inferencia inconclusa pasó aislada. La ejecución monolítica queda como limitación de tiempo de la suite, no como fallo observado en XML/PDF. La primera pasada modular tuvo fallos de entorno por Typer ausente y por intentos de red de `uv`, corregidos en la repetición.

Para **calibrar** una regla de cobertura y cualquier umbral hace falta un corpus PDF autorizado con etiquetas humanas por página: vacía legítima, imagen-only, texto vectorizado, capa textual preexistente válida o defectuosa, mixto, fuente/CMap dudosos, rotación y páginas fallidas. Medir falsos completos y falsos parciales, abstenciones y calidad textual por familia/idioma. Los fixtures sintéticos bastan para detectar el falso `image_only`, pero no estiman tasas reales ni justifican un porcentaje.

**Decisión del mantenedor (2026-12-29):** no hay corpus PDF etiquetado disponible. Se mantiene el gate binario y conservador de CORPUS-12; no se introduce ni se anuncia un umbral numérico calibrado. La calibración queda pendiente de disponer de documentos autorizados y etiquetas humanas por página.

## Decisiones antes de estabilizar interfaces

1. **Resuelta por decisión del mantenedor:** `fields-2` seguro predeterminado; `fields-1` permanece explícito para reproducibilidad. Revisar la configuración de fuentes XML antes de migrar, especialmente campos con marcado en línea o subárboles deseados.
2. Mantener un archivo CSV/JSON completo como unidad de permiso y split hasta que exista un contrato por fila con linaje y grupos de fuga.
3. **Corregida:** detección de imágenes PDF usadas; mantener el gate binario. Posponer umbrales numéricos hasta tener etiquetas humanas; `PDF_COVERAGE` no es un score de fidelidad.
4. Antes de procesar PDFs hostiles a escala, decidir aislamiento/timeout duro: los límites estructurales actuales no acotan el tiempo de CPU. Integrarlo en CORPUS-13 o en la fase de ejecución robusta, sin presentarlo como resuelto por la cobertura.
