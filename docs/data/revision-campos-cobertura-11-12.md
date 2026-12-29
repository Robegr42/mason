# Revisión de CORPUS-11/12: selección de campos y cobertura PDF

**Fecha:** 2026-12-29. **Estado:** revisión técnica; no ratifica contratos públicos ni calibra umbrales con un corpus humano. Se basa en el checkout `feat/corpus-pipeline`, `CORPUS_PIPELINE_SPEC.md`, los tests sintéticos existentes y cinco casos sintéticos adicionales ejecutados sin modificar código de extracción.

## Conclusión operativa

- **CORPUS-11:** mantener provisionalmente **un documento por archivo** y un split para todo el archivo, coherente con `SourceRecord` y el pipeline actual. No presentar filas CSV/JSON como ejemplos independientes. La selección XML requiere cerrar dos decisiones antes de considerar estable su API pública o exportar XML sensible: si elegir un elemento autoriza todo su subárbol textual y cómo distinguir namespaces.
- **CORPUS-12:** conservar por ahora el gate binario y conservador: página material sin texto ⇒ revisión parcial; PDF mixto rechazado por defecto y nunca entrenado aun con `allow_partial_documents`. Corregir la clasificación de recursos de imagen no usados antes de confiar en los conteos `image_only`. No fijar un porcentaje numérico de cobertura a partir de los fixtures actuales.

## Hallazgos verificables

| Prioridad | Evidencia del checkout / reproducción | Impacto | Acción recomendada |
|---|---|---|---|
| Alta | `XmlExtractor._xml_text()` usa `element.itertext()`. Al seleccionar `book/body`, un fixture `<body>public<private>SECRET</private></body>` emite también `SECRET`. La documentación anterior decía que no incluía elementos no seleccionados; se corrigió para describir el comportamiento real. | La ruta a un padre autoriza de hecho todo su texto descendiente, con posible sobreinclusión de datos. | Definir selección de texto directo como opción segura por defecto y un `include_descendants` explícito si se necesitan subárboles; decidir compatibilidad antes de cambiar `XmlFieldConfig`/schema. |
| Alta | `XmlExtractor.walk()` compara `_local(tag)`. Un fixture con `a:book/a:title` y `b:book/b:title` de URIs distintos genera **dos** bloques para la regla `book/title`, incluido el valor del segundo namespace. `xml.root` también usa nombre local. | Un perfil que pretende seleccionar un namespace puede seleccionar otro. | Añadir URI de namespace en el perfil o rechazar coincidencias ambiguas; conservar local-name-only solo como modo explícito. |
| Media | `RecordsExtractionConfig.fields` es una lista común para JSON, JSONL, CSV y TSV en un mismo run; `RecordsExtractor` exige esos campos en cada registro. El pipeline crea un `SourceRecord`/`document_id` por archivo. | Es compatible con la arquitectura actual, pero no modela permisos/splits ni identidad por fila; esquemas distintos requieren runs separados. | Mantener un archivo como unidad de permiso/split y documentarlo; un documento por fila necesitaría IDs, manifiestos y grupos nuevos. Para formatos con campos divergentes, usar runs separados hasta aprobar config por formato. |
| Alta | `PdfExtractor._page_evidence()` marca `has_images=True` si `/Resources/XObject` contiene una imagen, aunque ninguna operación `Do` la use. En el fixture de dos páginas (texto + página sin contenido con imagen solo declarada), la segunda se clasifica `image_only`; con `Do` real produce el mismo estado. | Falso positivo de cobertura material y rechazo de un documento que podría tener una página vacía legítima. | Exigir uso observado de imagen inline o XObject en operaciones para `image_only`; si no se puede resolver un Form XObject, usar `uncertain`. Añadir fixture de recurso no usado a `test_pdf.py`. |
| Media | `PDF_COVERAGE.complete` se basa en presencia de algún carácter utilizable por página y ausencia de páginas materiales sin texto. `evaluate_quality()` separadamente pone U+FFFD en abstención/bloqueo y PUA en revisión. | Cobertura estructural no prueba Unicode ni orden correctos; `complete` puede convivir con calidad de extracción dudosa. | Mantener nombres y decisiones separados; no convertir `complete` en permiso de entrenamiento. Incorporar resultados de calidad y del futuro diagnóstico CID al reporte de selección, sin cambiar el significado de cobertura. |

## Pruebas de revisión y calibración pendiente

Se reprodujeron cuatro escenarios sintéticos directos: XML descendiente seleccionado, PDF con recurso de imagen no usado, PDF con imagen realmente dibujada y PDF con operador de texto sin caracteres. Los resultados observados fueron `True`, `image_only`, `image_only` y `uncertain`; un quinto fixture con dos namespaces obtuvo dos coincidencias en vez de una. La suite de datos previa a esta revisión pasó 116 pruebas en Python 3.13; esta revisión solo cambió documentación y planes, no código de extracción.

Para **calibrar** una regla de cobertura y cualquier umbral hace falta un corpus PDF autorizado con etiquetas humanas por página: vacía legítima, imagen-only, texto vectorizado, capa textual preexistente válida o defectuosa, mixto, fuente/CMap dudosos, rotación y páginas fallidas. Medir falsos completos y falsos parciales, abstenciones y calidad textual por familia/idioma. Los fixtures sintéticos bastan para detectar el falso `image_only`, pero no estiman tasas reales ni justifican un porcentaje.

## Decisiones antes de estabilizar interfaces

1. Elegir semántica XML: **recomendado** texto directo por defecto y descendientes opt-in; fijar además namespace URI o rechazo de ambigüedad. La API actual está sin commit, por lo que conviene resolverlo antes de publicar documentación como contrato estable.
2. Confirmar que un archivo CSV/JSON completo es la unidad de permiso y split. Mantener el modelo actual hasta que exista un contrato por fila con linaje y grupos de fuga.
3. Corregir el uso de recursos de imagen PDF y mantener el gate binario. Posponer umbrales numéricos hasta tener etiquetas humanas; registrar explícitamente que `PDF_COVERAGE` no es un score de fidelidad.
4. Antes de procesar PDFs hostiles a escala, decidir aislamiento/timeout duro: los límites estructurales actuales no acotan el tiempo de CPU. Integrarlo en CORPUS-13 o en la fase de ejecución robusta, sin presentarlo como resuelto por la cobertura.
