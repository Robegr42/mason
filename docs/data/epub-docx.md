# EPUB y DOCX locales (CORPUS-09/10)

Los extractores `EpubExtractor` y `DocxExtractor` producen `DocumentIR` 1.1 desde archivos ZIP locales, sin red, ejecución de macros, OCR ni dependencias nuevas. El pipeline acepta `.epub` y `.docx` solo si `data_curation.extraction.formats` los habilita explícitamente. Reutiliza snapshots, vistas TXT/Markdown, permisos y manifiestos 1.1 del pipeline documental. La admisibilidad ZIP no concede permiso de entrenamiento ni autoridad normativa.

## Frontera compartida

`SafeArchive` valida rutas relativas, duplicados, symlinks, cifrado ZIP, número de entradas, bytes comprimidos/descomprimidos y razón de expansión. Lee miembros con cuota efectiva. XML se analiza tras un pase Expat que prohíbe DTD, entidades declaradas y referencias externas, y limita tamaño y profundidad. El inventario también preflighta `.xml`, `.rels`, `.opf` y `.xhtml` dentro del ZIP. Los errores se devuelven como diagnósticos tipados, sin incluir texto privado de miembros.

Los límites predeterminados del extractor autónomo son 32 MiB de archivo y bytes comprimidos, 64 MiB descomprimidos, 1000 entradas, razón 100, 8 MiB por XML y profundidad XML 64. Dentro del pipeline toman los límites existentes de `ingestion`; no hay configuración global nueva ni cambio del digest de configuraciones TXT/Markdown/HTML anteriores.

## EPUB

Se exige `mimetype` igual a `application/epub+zip`, un único `rootfile` en `META-INF/container.xml`, OPF válido, manifest y `spine`. Los recursos XHTML se extraen en orden de `spine`, sin ordenar por nombre. Los ítems `linear="no"` y los recursos con propiedad `nav` se omiten para evitar duplicar índices; las notas presentes en XHTML lineal se conservan mediante el perfil `document` del extractor XHTML. Los localizadores y hashes de revisión vinculan cada bloque al archivo EPUB y al miembro concreto. Un recurso remoto, ausente, fuera del ZIP o cifrado si pertenece al texto lineal causa rechazo. `encryption.xml` sobre una fuente o imagen no se interpreta como DRM textual; solo se bloquean los recursos textuales del `spine` afectados. Un libro sin texto extraíble devuelve `EMPTY_TEXT`.

Se reutilizan las opciones `extraction.html` cuando `epub` está habilitado. El perfil por defecto es `document`; `article` existe como opt-in técnico, pero se debe evitar para libros porque puede suprimir material editorial. No se implementan EPUB fixed layout, lectura de imágenes, MathML semántico, CSS ni recursos remotos. Ítems lineales no XHTML producen `EPUB_UNSUPPORTED_SPINE_ITEM` y no se consideran texto extraído.

## DOCX

La relación `officeDocument` identifica el XML principal. Se recorren sus hijos `body` en orden real: párrafo, tabla, párrafo conserva ese orden. Las tablas mantienen filas y celdas; estilos de encabezado `Heading1`–`Heading6` se reflejan en `heading`. La numeración explícita `numPr` se agrupa en listas consecutivas, con `numbering.xml` para distinguir viñetas de numeración. Se toma la vista final: `w:del` y `w:moveFrom` se omiten, `w:ins` y `w:moveTo` se incluyen. Se añaden las notas al pie y al final referenciadas una vez, en orden de referencia, después del cuerpo. Los encabezados y pies se omiten por defecto; `DocxExtractor(include_headers=True)` los añade para revisión. Elementos como dibujos, objetos y tablas anidadas no reconstruidos emiten `DOCX_UNSUPPORTED_ELEMENT`. Una parte de macros produce `DOCX_MACRO_PRESENT` y no se interpreta ni ejecuta.

No se ejecutan macros ni partes ActiveX. No hay representación semántica de ecuaciones, cambios complejos de sección, comentarios ni listas heredadas solo del estilo. La ausencia de una nota referenciada emite `DOCX_NOTE_MISSING`. Los casos no soportados requieren revisión humana antes de depender de una vista completa.

## Verificación

`tests/data/test_structured_archives.py` usa ZIP/OOXML sintéticos: orden de spine contra nombres, exclusión de nav, cifrado textual, libro sin texto, orden párrafo-tabla-párrafo, eliminación e inserción, cuotas, path traversal, DTD/entidad externa e integración del pipeline con `verify_run`. No usa red, modelos ni documentos ajenos.
