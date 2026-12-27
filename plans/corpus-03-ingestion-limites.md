# CORPUS-03 — Ingestión y límites básicos

**Estado:** implementado y verificado con pruebas enfocadas; pendiente de revisión del mantenedor.

**Fuente:** `CORPUS_PIPELINE_SPEC.md` §4, §16 y §18, lote 03.

**Dependencia:** CORPUS-02; usar DocumentIR, diagnósticos y registro de extractores reales.

**Resultado esperado:** inventario determinista de archivos locales con hash de bytes, formato preliminar, límites, seguridad, estado por archivo y aliases binarios. No se extrae texto todavía.

## Objetivo

Establecer una frontera segura entre archivos no confiables y extractores. Una extensión no es prueba de formato; una firma o estructura reconocida no garantiza extracción correcta. Cada archivo descubierto debe terminar con un estado o diagnóstico rastreable, aunque no sea admisible.

## Impacto arquitectónico y operaciones de archivos

| Operación | Ruta orientativa | Responsabilidad |
|---|---|---|
| Crear | `mason/data/ingestion/scanner.py` | Recorrido local seguro, orden estable e inventario. |
| Crear | `mason/data/ingestion/detection.py` | Clasificación por contenido de texto, binario, PDF y ZIP; discrepancia de extensión. |
| Crear | `mason/data/ingestion/validation.py`, `security.py` | Cuotas, rutas/symlinks y preflight ZIP/XML sin ejecución ni extracción insegura. |
| Crear | `tests/data/test_ingestion.py`, `docs/data/ingestion.md` | Fixtures de seguridad y documentación de límites/resultados. |
| Actualizar | API mínima de `mason.data` | Exponer inventario y resultados tipados sin acoplar CLI o Constitución. |

Los nombres internos son orientativos: preferir menos módulos con comportamiento real a un árbol vacío. No modificar `mason.contracts` ni el hash de revisiones existentes sin demostrar necesidad.

## Pasos de ejecución

1. **03.1 — Contrato y estados.** Definir raíz, inclusiones/exclusiones, cuotas, política de symlinks y resultado por archivo. Distinguir descubierto, admisible y enviado a extractor; usar diagnósticos tipados de CORPUS-02.
2. **03.2 — Scanner.** Recorrer en orden reproducible; no seguir enlaces fuera de raíz ni entrar en outputs/temporales. Registrar omitidos y evitar loops o dobles recorridos.
3. **03.3 — Hash y límites.** Calcular SHA-256 por streaming con búfer acotado; aplicar cuota por archivo y total durante lectura. Aislar errores de apertura, desaparición o cambio de tamaño.
4. **03.4 — Detección por contenido.** Reconocer firmas PDF/ZIP y candidatos de texto; distinguir binario/desconocido. Una extensión falsa produce discrepancia, no selección automática de parser.
5. **03.5 — Preflight ZIP/XML.** Revisar rutas absolutas, traversal, symlinks internos, número de entradas, tamaños y ratios; no descomprimir a disco. Definir rechazo de DTD, entidades externas, red y límites XML para adaptadores futuros.
6. **03.6 — Alias binarios.** Agrupar hashes idénticos con representante estable, conservando todas las rutas/procedencias. No confundir este paso con deduplicación textual del lote 21.
7. **03.7 — Pruebas y documentación.** Fixtures inocuos de extensión falsa, ruta insegura, ZIP traversal/cuotas, symlink externo, sobrecuota, duplicados y errores aislados; documentar límites y estados.

## Estrategia de pruebas y aceptación

- Archivo con extensión falsa, ruta insegura o sobre cuota no alcanza un extractor; los originales no cambian.
- Dos recorridos del mismo conjunto y configuración producen orden y selección de representante iguales.
- Un fallo de archivo no aborta el inventario y todo archivo descubierto aparece con estado o diagnóstico.
- Hash de streaming coincide con SHA-256 de los bytes de fixtures; aliases mantienen cada procedencia.
- ZIP y XML peligrosos se rechazan sin extracción a disco, acceso a red ni ejecución de contenido.
- Ejecutar tests de datos y regresión documental con Python 3.13, sin OCR ni suite constitucional completa.

## Riesgos y decisiones abiertas

- Carrera entre inspección de ruta, `stat` y lectura: aplicar límites durante lectura y marcar cambios observados.
- Documento válido de firma puede estar corrupto; clasificación no equivale a aceptación ni permiso.
- Fijar valores de cuota y política de symlinks conservadores en configuración; si no hay política de proyecto, denegar escape de raíz.
- XML/ZIP deben quedar seguros sin exigir todavía los parsers de DOCX, EPUB u ODT.

## Criterio de terminado

Lote aceptado cuando extensión falsa, ruta insegura y archivo sobre cuota no llegan al extractor; errores quedan aislados, inventario y aliases son deterministas, y originales permanecen intactos.

## Evidencia de ejecución

Implementación en `mason/data/ingestion/`, API en `mason/data/__init__.py`, documentación en `docs/data/ingestion.md` y fixtures sintéticos en `tests/data/test_ingestion.py`. El inventario conserva rutas, hash, diagnósticos y alias; la entrega al registro requiere un representante admisible y un `Source` con hash coincidente.

Verificado con `/home/robe/.local/share/uv/python/cpython-3.13-linux-x86_64-gnu/bin/python3.13 -m unittest discover -s tests/data -v`: 18 pruebas aprobadas, incluidas regresiones de DocumentIR y fixtures BOM UTF-16/32, texto regional, binarios con NUL, formatos falsos, cuotas, traversal ZIP, XML inseguro, symlink externo, errores aislados y duplicados. `git diff --check` sin errores. No se ejecutaron pruebas de Constitution ni la suite completa.

La detección regional es heurística y no identifica la codificación; el consumidor deberá validar los candidatos. La admisibilidad no concede permisos. No hay extractor TXT, OCR ni exportación.
