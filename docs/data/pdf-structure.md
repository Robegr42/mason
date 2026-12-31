# CORPUS-18: párrafos y ruido local PDF opt-in

## Activación y compatibilidad

`extraction.pdf.structure: true` requiere `extraction.pdf.layout: true`; ambas opciones están apagadas por defecto. La política `pdf-structure-2` entra en el digest y la cobertura pasa a esquema 1.5. Solo transforma páginas con líneas geométricas ordenadas y rotación 0. Las demás conservan la salida previa y se cuentan como abstenciones.

## Transformación y linaje

`mason/data/normalization/pdf_structure.py` une líneas próximas de una misma columna en hojas `paragraph` con procedencia de todas las líneas, `source_line_ids` y reglas aplicadas. Líneas cortas que podrían ser versos y marcas simples de lista conservan el salto. Quita un guion ASCII final únicamente cuando la línea siguiente comienza por un sufijo admitido (ción, ciones, mente, miento o mientos) y el extremo estimado de la anterior alcanza al menos el 65 % del ancho de página. Los demás guiones permanecen. Es una regla geométrica conservadora, no una validación léxica.

Solo se generalizan cifras en patrones de paginación. Los demás textos con números y las referencias protegidas permanecen. Una cabecera/pie requiere texto normalizado repetido en al menos tres páginas y en el 75 % de páginas, con posición estable (variación máxima 5 % en x y 3 % en y). La misma cadena en el cuerpo permanece. Un duplicado local de capa requiere texto idéntico y cuatro coordenadas a no más de una unidad. Si suprimir todas las líneas vaciaría la página, se conserva el bloque de líneas original.

`PDF_COVERAGE.structure` y `PDF_STRUCTURE` incluyen conteos y recibos de supresión con localizador, ID, caja, hash de texto y causa, sin publicar texto excluido. El snapshot y `verify_run` protegen la integridad de diagnósticos y vistas; el PDF original permanece bajo la política de fuentes. La normalización posterior de prosa puede crear otra revisión derivada. Permisos, finalidad y gate de parcialidad no cambian.

`tests/data/test_pdf_structure.py` cubre unión, guiones, cabeceras/números frente a texto del cuerpo, capa duplicada, abstención, snapshot, vistas y `verify_run`. Las reglas no identifican de forma universal listas, versos, código, tablas, notas ni fórmulas; cuando se reconozcan señales de estructura distinta de prosa deben conservarse. No es deduplicación entre documentos ni prueba de visibilidad semántica.
