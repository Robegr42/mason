# CORPUS-14: diagnóstico CID, CMap y mapas de caracteres PDF

CORPUS-14 añade una inspección local y opt-in de fuentes, codificaciones,
CMaps, `ToUnicode`, `CIDSystemInfo`, `CIDToGIDMap`, descriptores y
`ActualText` en PDF ya parseados por `pypdf`. El objetivo es **diagnosticar
y conservar evidencia**, no recuperar ni reescribir caracteres. No hay OCR,
renderizado, red, descarga de CMaps o fuentes, modelos ni sustitución
especulativa de Unicode. La recuperación determinista opt-in se añadió en
CORPUS-15; su contrato está en [pdf-recovery.md](pdf-recovery.md).

Sin activar la opción, las revisiones, digests, diagnósticos y cobertura de
CORPUS-12/CORPUS-13 permanecen sin cambios.

## Activación y compatibilidad

La opción vive en la configuración PDF existente:

```yaml
data_curation:
  extraction:
    formats: ["pdf"]
    pdf:
      character_diagnostics: true
      max_stream_bytes: 16777216
      max_output_chars: 16777216
```

- `character_diagnostics` es un booleano; por defecto es `false`. Un valor no
  booleano produce `CONFIG_INVALID`. Solo se declara con `formats` que incluya
  `"pdf"`.
- Con la opción inactiva no aparece en `effective_dict()`, no cambia el digest
  de configuración y no se emite ningún diagnóstico adicional.
- Activada, la política `pdf-character-diagnostics-1`, la versión de esquema
  `1.0`, las versiones de inspección y todos los límites internos entran en
  `DocumentRevision.config_sha256`. El resumen también se enlaza en
  `PDF_COVERAGE` con esquema `1.2`.
- El informe completo queda en el diagnóstico inmutable
  `PDF_CHARACTER_DIAGNOSTICS` del `DocumentIR`. No se crea un segundo pipeline
  ni un almacén paralelo. El snapshot y `verify_run` conservan y verifican el
  informe como parte de la revisión.

## Evidencia disponible y lagunas

- `pypdf` 7.1.0 expone los diccionarios y streams originales, los recursos
  heredados de página, `ToUnicode`, `Encoding`, descendientes CID y el árbol
  de fuentes. También expone las operaciones de contenido con los bytes
  originales de literales y cadenas hexadecimales (`original_bytes`).
- La extracción de alto nivel de `pypdf` no expone de forma fiable el código
  original, la longitud de código ni el mapeo aplicado por glifo. Por eso
  CORPUS-14 no deduce el mapeo a partir del texto ya decodificado: inspecciona
  el contenido original con un analizador acotado de operadores de texto
  (`Tf`, `Tj`, `TJ`, `'`, `"`, `BDC`/`BMC`/`EMC` y pila gráfica).
- Los adaptadores alternativos de CORPUS-13 (`pypdfium2`, `pdfminer.six`)
  devuelven solo candidato textual y metadatos de intento en su proceso hijo;
  no exponen códigos originales ni mapas de fuente. La inspección de
  caracteres se ejecuta siempre en el proceso padre sobre el PDF original
  parseado por `pypdf`, separada del candidato elegido.
- `pypdf` no expone de forma completa `usecmap` externo, CMaps predefinidos
  no incrustados, `fontTools`, cmap de fuentes incrustadas ni nombres de
  glifo fuera de sus tablas estáticas. CORPUS-14 no descarga nada y marca esos
  casos como `unknown`, no los completa por intuición.
- Los recursos dentro de Form XObjects no se recorren recursivamente en este
  lote. Si el texto extraído existe pero no se observó ningún operador/código
  de texto en el contenido de página inspeccionado, la página se marca
  `unknown` (`page_text_not_reached`) y se abstiene. Si se invoca un Form
  XObject o un XObject no resoluble junto a texto del candidato, también se
  marca `unknown` (`form_xobject_not_inspected`/`xobject_unresolved`) en vez
  de asumir que la parte no recorrida está mapeada.
- Anotaciones, apariencias, etiquetas OCG y extracción de imágenes quedan
  fuera. El cifrado se rechaza antes (CORPUS-12) sin eludirlo.

## Esquema del informe

`PDF_CHARACTER_DIAGNOSTICS` contiene `details.characters` con:

```json
{
  "schema_version": "1.0",
  "policy_version": "pdf-character-diagnostics-1",
  "inspection_version": "1.0",
  "limits": {"max_fonts_per_page": 16, "max_document_fonts": 512},
  "summary": {
    "pages_inspected": 1,
    "pages_with_material_loss": 0,
    "fonts_inspected": 1,
    "states": {"mapped": 1},
    "truncated": false,
    "limit_reached": false
  },
  "pages": [
    {
      "page": 1,
      "state": "mapped",
      "reason": null,
      "material_loss": false,
      "inspection_complete": true,
      "limit_reached": false,
      "candidate": {"engine": "pypdf", "version": "7.1.0"},
      "text_operators": 1,
      "content_operations": 3,
      "actual_text": {"spans": 0, "characters": 0, "invalid_spans": 0},
      "fonts": [
        {
          "resource": "/F1",
          "fingerprint": "sha256-de-los-objetos-relevantes",
          "subtype": "/Type0",
          "base_font": "/ABCDEF+Example",
          "descendant_subtype": "/CIDFontType2",
          "encoding": {"kind": "name", "name": "/Identity-H",
                       "state": "valid", "reason": null,
                       "codespace_ranges": 1, "cid_entries": 0,
                       "has_usecmap": false, "limit_reached": false},
          "to_unicode": {"present": true, "state": "valid", "reason": null,
                         "entries": 2, "codespace_ranges": 1,
                         "mapped_observed": 2, "unmapped_observed": 0,
                         "multi_character_mappings": 0,
                         "limit_reached": false, "has_usecmap": false},
          "cid_system_info": {"registry": "Adobe",
                              "ordering": "Identity", "supplement": 0},
          "cid_to_gid_map": "identity",
          "font_descriptor": {"present": true, "font_name": "/Example",
                              "embedded": ["FontFile2"]},
          "available_maps": ["to_unicode", "cid_to_gid", "embedded_font"],
          "state": "mapped",
          "reasons": [],
          "material_loss": false,
          "observed_codes": [
            {"length": 2, "code": 1, "count": 1, "state": "mapped",
             "mapped_count": 1, "actual_text_count": 0,
             "unmapped_count": 0, "evidence": ["to_unicode"]}
          ],
          "observed_codes_truncated": false,
          "unresolved_bytes": 0,
          "limit_reached": false
        }
      ],
      "signals": {
        "source": {"replacement": 0, "pua": 0, "controls": 0, "cid": 0},
        "extracted": {"replacement": 0, "pua": 0, "controls": 0, "cid": 0},
        "correlations": []
      },
      "page_issues": []
    }
  ]
}
```

El ejemplo abrevia `limits`; el informe real incluye todos los presupuestos
versionados. Los campos de `encoding` varían según sea nombre, diccionario o
stream CMap (por ejemplo `differences`/`unresolved_differences` en fuentes
simples). No se incluye texto extraído, cadenas decodificadas ni bytes de
streams: solo metadatos, huellas SHA-256, códigos numéricos con su longitud,
conteos y códigos estables de motivo. Los nombres de fuente/recurso pueden
contener etiquetas de subset; la identidad usa una huella de los objetos
relevantes (codificación, `ToUnicode`, descendiente, descriptor y streams
incrustados acotados), no el nombre de subset aislado.

## Estados y política conservadora

| Estado | Evidencia | Efecto en la página |
|---|---|---|
| `mapped` | Todos los códigos observados tienen un Unicode único mediante `ToUnicode`, codificación simple estándar, CMap incrustado o `ActualText` no vacío. | Se conserva el texto del candidato sin alterarlo. |
| `partial` | Hay una asignación estructural válida que cubre parte de los códigos observados, pero no todos. | Pérdida material: la página se marca incierta y no se acepta automáticamente su texto. |
| `missing` | Falta el mapa aplicable (por ejemplo fuente simple sin codificación utilizable). | No se completa; se abstiene si hay texto observado. |
| `invalid` | CMap/stream/`ToUnicode`/codificación estructuralmente inválidos, longitudes o UTF-16 inválidos, bloques truncados, cuentas incoherentes. | Evidencia inválida: abstención material. |
| `ambiguous` | Rangos de códigos solapados con longitudes distintas, mapeos duplicados en conflicto o código que admite más de una interpretación. | Evidencia insuficiente: abstención material. |
| `unknown` | Mapa ausente en fuente CID sin `ToUnicode` (`cid_without_unicode_map`), CMap externo/predefinido no resuelto, recursos faltantes, límites agotados, texto extraído sin códigos inspeccionados. | No se asume Unicode: abstención material. |

Notas de interpretación:

- `Identity-H`/`Identity-V` solo fijan el tipo de codificación; no convierten
  un CID en Unicode. Un `Type0` sin `ToUnicode` queda `unknown` aunque el motor
  haya producido texto plausible por su cuenta.
- Una fuente CID con `ToUnicode` válido, una fuente simple con codificación
  estándar y un PUA mapeado explícitamente son válidos: no se rechazan por su
  rango ni por ser CID.
- Un `ToUnicode` válido puede mapear ligaduras o varias unidades Unicode
  (`multi_character_mappings`); es evidencia válida, no error. El diagnóstico
  no afirma verificación semántica: un mapeo estructuralmente válido que
  apunte a un carácter plausible pero erróneo se registra tal cual y no se
  corrige.
- `codespace` se respeta para códigos de longitud variable (`1..4` bytes).
  Un byte fuera de los rangos queda como `unresolved_bytes`; un solapamiento
  ambiguo de longitudes detiene la segmentación con `ambiguous_code_length`.
- `ActualText` se registra por número de tramos/caracteres y como evidencia
  de cobertura; su contenido literal no se copia al informe.
- Cuando el diagnóstico detecta pérdida material en una página que de otro
  modo tendría texto utilizable, el extractor retira ese texto de la revisión
  aceptada, marca la página `uncertain` con razón del diagnóstico y añade
  `PDF_CHARACTER_MAPPING_UNCERTAIN`. El documento queda parcial y sigue el
  gate `allow_partial_documents` existente; nunca se exporta una página
  incierta al corpus de entrenamiento. Si ninguna página queda aceptable, el
  resultado es `FAILED` con `PDF_CHARACTER_MAPPING_UNCERTAIN`.
- Si se agota un presupuesto de inspección se emite además
  `PDF_CHARACTER_INSPECTION_LIMIT` y la página afectada es `unknown` material.

## Señales contextuales y `(cid:n)` literal

Las señales de texto (`(cid:n)`, U+FFFD, controles, PUA) se comparan con la
decodificación independiente de los códigos originales:

- Si la señal ya existe en el texto fuente decodificado con evidencia de
  mapa, la correlación es `literal_source`. Un `(cid:123)` literal en un
  documento técnico no se marca como artefacto del extractor solo por su
  forma léxica.
- Si la decodificación fuente es completa y la señal aparece en la salida del
  candidato sin respaldo en el fuente, la correlación es
  `artifact_suspected` y activa abstención material.
- Si la decodificación fuente está incompleta, la correlación es `unknown` y
  no se acusa al backend por coincidencia.

Cuando el informe confirma que todos los marcadores CID del documento son
`literal_source` con `unexplained_count == 0`, la evaluación de calidad
existente deja de añadir el bloqueo léxico `UNRESOLVED_CID` por esos
marcadores. Sin `PDF_CHARACTER_DIAGNOSTICS`, o si hay cualquier artefacto o
marcador no explicado, el comportamiento histórico de calidad se conserva.
El informe sigue siendo evidencia de extracción, no una autorización de uso.

## Límites y seguridad

Los límites se aplican en todos los recorridos y forman parte del digest de
configuración al activar la opción:

- `max_code_bytes`: 4 bytes por código fuente.
- `max_fonts_per_page`: 16 recursos de fuente usados por página;
  `max_document_fonts`: 512 entradas de fuente en el informe.
- `max_content_operations`: 200.000 operaciones de contenido;
  `max_code_occurrences_per_page`: 200.000 apariciones de código;
  `max_observed_codes_per_font`: 64 códigos distintos.
- `max_cmap_bytes`: 256 KiB por CMap (además de `max_stream_bytes`);
  `max_cmap_tokens`: 50.000; `max_cmap_token_bytes`: 1.024;
  `max_cmap_entries`: 8.192; `max_cmap_ranges`: 1.024;
  `max_cmap_codespace_ranges`: 64; `max_cmap_range_array`: 4.096.
- `max_differences`: 1.024; `max_marked_depth` y `max_graphics_stack`: 64;
  `max_object_depth`: 16.
- `max_font_fingerprint_stream_bytes`: 256 KiB y `max_fingerprint_streams`: 8
  para huellas de streams incrustados.
- `max_page_decode_chars` y `max_actual_text_chars`: 1.000.000 caracteres.

Los límites de trabajo son deterministas y no dependen del reloj ni de la
carga de la máquina; por eso la revisión es reproducible. `pypdf` sigue
aplicando sus propios límites de parser y `jbig2dec_binary=None`. No se usan
subprocesos, red, modelos ni lectura de imágenes. Los stream de CMap se leen
solo mediante objetos ya validados por `pypdf` y el informe nunca expone sus
bytes. Los streams de fuente incrustados solo se usan para hash acotado, no se
interpretan en este lote.

## Integración con fallback de CORPUS-13

Con `fallback_backends` configurado, el orden de CORPUS-13 se conserva:
`pypdf` extrae primero; los motores alternativos solo se intentan ante el
disparador existente o con `compare_pages: true`. El diagnóstico de
caracteres:

- inspecciona el PDF original y la página concreta, no el texto ya
  seleccionado como única fuente;
- registra en `pages[].candidate` el motor y la versión del candidato elegido
  (o `null` si la página quedó sin candidato), de modo que el resultado del
  fallback y la inspección original quedan diferenciados;
- no modifica la selección de CORPUS-13 ni su reporte `fallback.attempted_pages`;
- si el candidato elegido todavía tiene una pérdida material de mapa o una
  señal de artefacto no explicada, abstiene la página en lugar de aceptarla.

Si el fallback no está activo, esta inspección no ejecuta ningún motor
alternativo ni cambia la extracción de CORPUS-12. El `PDF_COVERAGE` pasa a
esquema `1.2` al activar el diagnóstico e incluye un resumen `characters`
además de conservar `fallback` cuando corresponde.

## Pruebas y verificación

`tests/data/test_pdf_characters.py` usa fixtures sintéticos propios con
objetos PDF deterministas y cubre:

- `ToUnicode` válido con `bfchar`, `bfrange`, códigos de longitud variable
  mediante CMap de codificación incrustado, CJK con `Identity-H`/`Identity-V`
  y ligaduras; `/CIDSystemInfo`, `/CIDToGIDMap`, descriptor y fuente incrustada;
- `ToUnicode` parcial, ausente en `Type0`, malformado, conflictivo, con rangos
  de códigos solapados y límites de fuentes/códigos/apariciones;
- dos fuentes subset con el mismo `/BaseFont` y mapas distintos con huellas
  distintas;
- `(cid:123)` literal frente a artefacto simulado del extractor y texto
  extraído sin operador fuente inspeccionado;
- `ActualText`, PUA mapeado legítimamente y Unicode plausible pero erróneo sin
  sustitución inventada;
- integración con fallback opt-in y candidato elegido por página;
- configuración/digest, rechazo de booleanos inválidos, pipeline con snapshot,
  `verify_run`, calidad contextual del CID literal, ausencia de texto en el
  informe, import ligero sin `pypdf` y ausencia de OCR/red/subprocesos.

Comando de verificación (Python 3.13):

```bash
.venv/bin/python -m unittest discover -s tests/data -v
```

Resultado: **138 pruebas OK** (129 previas de datos + 9 nuevas). También se
comprueban `git diff --check` e importación ligera de `mason.data` y
`mason.data.extractors.pdf_characters` sin cargar `pypdf`. No se ejecutaron
modelos, OCR, renderizado, red ni la suite constitucional completa.

## Integración con recuperación determinista (CORPUS-15)

`character_recovery: true` exige `character_diagnostics: true` y activa el
resolver descrito en [pdf-recovery.md](pdf-recovery.md). El informe
`PDF_CHARACTER_DIAGNOSTICS` y su esquema público sin texto se conservan; el
inspector expone además, solo en memoria, la secuencia ordenada de códigos y
fuentes al resolver, que decide `recovered` o `abstained`. La revisión añade
`PDF_CHARACTER_RECOVERY` y `PDF_COVERAGE` 1.3 con el resumen de recuperación,
mantiene `PDF_CHARACTER_DIAGNOSTICS` con la evidencia original y actualiza la
severidad de calidad cuando todas las pérdidas materiales se resuelven de
forma verificable. Sin activar la recuperación, este contrato permanece
idéntico. Al activar la captura de recuperación, la lectura de `NumberObject`
en `/Differences` permite que las diferencias de fuentes simples se
resuelvan en lugar de marcarse inválidas.

## Límites y decisiones abiertas

- CORPUS-14 no recupera por sí solo ni invierte CMap, nombres de glifo o cmap
  embebido; CORPUS-15 aplica solo correspondencias verificables con
  `ToUnicode`, `ActualText`, codificación simple/`Differences` o TrueType
  embebido acotado. La reparación estructural y las familias no soportadas
  siguen fuera de alcance y el PDF nunca se modifica.
- Los CMaps predefinidos no incrustados y `usecmap` externo no se descargan ni
  resuelven; se registran como `unknown` salvo que la evidencia local cubra
  todos los códigos observados. Form XObjects y anotaciones no se recorren en
  este lote y se absteine cuando el texto extraído no tenga códigos fuente
  atribuibles.
- No hay un plazo de reloj duro en proceso: el acotamiento se basa en cuotas
  deterministas de bytes, tokens, entradas, operaciones, códigos y
  profundidad, más los límites de `pypdf`. Si se aceptan PDFs hostiles a gran
  escala, debe revisarse el aislamiento temporal/por proceso.
- El umbral de materialidad es binario y conservador (cualquier pérdida
  material en una página con texto aceptable fuerza parcialidad/abstención).
  No existe corpus PDF humano etiquetado para calibrarlo; una futura política
  con umbrales necesitará revisión explícita del contrato.
- La inspección usa tablas estáticas de codificaciones/nombres de glifo
  incluidas en `pypdf` 7.1.0 sin red. Cambiar de versión mayor de `pypdf`
  exige revisar la compatibilidad de esas tablas y este documento.
