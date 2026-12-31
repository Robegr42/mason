# CORPUS-27 — Evaluación multiformato, regresiones y robustez

**Estado** · Implementado el incremento sintético y el protocolo local. Falta una referencia autorizada, representativa y separada del ajuste.

**Base revisada** · `feat/corpus-pipeline` en `9e79d18`. `CORPUS_PIPELINE_SPEC.md` §§6, 9, 10, 14–16 y §18, lote 27.

**Planes relacionados** · [CORPUS-17](corpus-17-reconstruccion-geometrica-pdf.md) · [CORPUS-18](corpus-18-parrafos-ruido-pdf.md) · [CORPUS-19](corpus-19-tablas-notas-ecuaciones.md) · [CORPUS-20](corpus-20-perfiles-idioma-calidad.md) · [CORPUS-22](corpus-22-deduplicacion-aproximada-fragmentos.md) · [CORPUS-24](corpus-24-descontaminacion-particiones-grupos.md) · [CORPUS-25](corpus-25-ejecucion-reanudacion-reportes.md)

## Objetivo y contratos existentes

Medir qué texto y estructura se conservan, qué documentos se excluyen incorrectamente y cuánto cuesta cada política. Convertir esas mediciones en criterios de publicación y decisiones sobre motores y perfiles.

`tests/data/curation_benchmark.py` compara layout con layout más estructura sobre cinco ejemplos PDF generados. Calcula CER y WER tras normalizar espacios y exige cero error en esa pequeña referencia estructurada. `tests/data/test_curation_regressions.py` cubre pérdida de títulos, guiones, anclajes, selección, privacidad, recuperación y evidencia. `mason/data/quality/service.py` mantiene la calidad de contenido sin calibrar. Estos resultados no estiman la precisión en documentos reales.

**Dependencias** · Empezar ahora con el protocolo y los ejemplos sintéticos. Coordinar los pares de similitud con 22, privacidad y permisos con 23, reserva de evaluación con 24 y métricas de recursos con 25. Incorporar 26 cuando existan las vistas. Entregar a 28 datos para decidir si compensa ampliar la escala.

## Impacto arquitectónico y operaciones previstas

| Operación | Ruta | Responsabilidad |
|---|---|---|
| Conservar y ampliar | `tests/data/curation_benchmark.py` | Prueba rápida reproducible y salida compatible para los cinco casos actuales. |
| Crear | `tests/data/benchmarks/` | Carga de referencias locales, métricas por categoría, comparación pareada e informe de regresión. |
| Ampliar | `tests/data/test_pdf_layout.py`, `tests/data/test_pdf_structure.py`, `tests/data/test_pdf_elements.py`, `tests/data/test_quality_profiles.py` | Casos difíciles y controles negativos. |
| Revisar | `mason/data/reports/`, `mason/data/quality/` | Exponer solo medidas que falten y documentar sus denominadores. Mantener la evaluación fuera del camino normal de extracción. |
| Documentar | `docs/data/benchmarks.md`, `AGENTS.md` | Protocolo, versiones, preparación autorizada y límites de interpretación. |

## Contrato propuesto

Cada referencia registra ID opaco, permiso de evaluación, procedencia, licencia, hash, formato, idioma, perfil, grupo de obra y anotaciones esperadas. Distinguir material sintético distribuible de material real restringido. Los archivos privados y sus transcripciones quedan fuera del repositorio. Mantener separados ajuste, validación y prueba por grupo y registrar versiones de cada conjunto.

El informe incluye configuración y digest, commit, versiones de motores, hardware, sistema, semilla, límites, muestra por categoría, errores, abstenciones, recursos y diferencias frente a la base. Las referencias ausentes o no autorizadas se declaran sin evaluar. No se contabilizan como aciertos.

## Pasos ordenados

1. Congelar la referencia sintética actual y definir la pauta de anotación humana. Incluir desacuerdos, revisión de etiquetas, límites de bloque, orden, tablas, notas, guiones y contenido que debe conservarse. Mantener una medida literal además de la comparación con espacios normalizados.
2. Ampliar la matriz con TXT y Markdown, HTML/XHTML, EPUB, DOCX, ODT, XML y registros. Para PDF incluir columnas, rotación, mapas de caracteres, recuperación, reparación, capas duplicadas, fórmulas e imágenes sin capa textual. Cubrir español, textos mixtos, escrituras no latinas, versos y código.
3. Ejecutar comparaciones pareadas de motores y opciones sobre los mismos documentos. Medir CER y WER, cobertura y orden por bloque, pérdidas legítimas, precisión de anclajes, exactitud de recuperación CID, aceptación y rechazo incorrectos y abstenciones. Separar resultados por perfil y presentar numeradores y denominadores.
4. Medir precisión y exhaustividad de duplicados y contaminación, falsos positivos de privacidad y preservación de grupos. Registrar documentos y MB por segundo, CPU, memoria máxima, almacenamiento, reintentos y frecuencia de fallback con caché fría y caliente.
5. Añadir pruebas defensivas locales de cuotas, archivos truncados, contenedores, rutas y enlaces, contenido activo inerte, límites de procesos y ausencia de red, OCR y cargas de modelos. Comprobar que diagnósticos no incluyan información restringida.
6. Generar un informe local reproducible y una versión compartible con resultados agregados. Comparar con la base congelada y exigir revisión de pérdidas de fidelidad aunque aumente el rendimiento. Documentar por separado la decisión de cambiar valores predeterminados.

## Pruebas y aceptación

- [x] Ejecutar `.venv/bin/python -m tests.data.curation_benchmark` y `.venv/bin/python -m unittest discover -s tests/data` sin datos privados ni descargas. Verificar `git diff --check`.
- [x] Una omisión, inversión de bloques o referencia equivocada introducida en una prueba empeora la métrica correspondiente. Una abstención no puede mejorar artificialmente la precisión ocultando la caída en cobertura.
- [x] Repetir con mismos datos y configuración conserva las decisiones y métricas de fidelidad. Separar la variación temporal y publicar las condiciones de medida.
- [ ] Antes de cerrar la evaluación real, documentar autorizaciones, particiones, revisión humana, resultados por categoría y criterios cuantitativos aprobados. Sin muestra autorizada, dejar esa parte abierta y conservar la política previa.

## Riesgos y decisiones al implementar

La distancia de edición exhaustiva del ejemplo pequeño puede ser costosa en libros completos. Medir por regiones alineadas y declarar los límites del cálculo. Decidir el tamaño muestral y los márgenes aceptables según variabilidad y coste de error por categoría. No calibrar `overall_quality` ni elegir un detector estadístico con los cinco ejemplos PDF.

## Resultado del incremento sintético

Se conservan las cinco entradas y la salida de `synthetic-1`. La matriz `synthetic-2` incluye 24 casos en 13 formatos. La política base activa layout y la candidata añade estructura, elementos, diagnóstico y recuperación. Las referencias sintéticas y los resultados por caso están congelados mediante SHA-256. Ver [protocolo y límites](../docs/data/benchmarks.md).

| Medida | Layout | Opciones adicionales |
|---|---:|---:|
| Positivos completos | 21/22 | 22/22 |
| Decisiones correctas de extracción | 23/24 | 24/24 |
| Ediciones de carácter literales | 16/332 | 0/332 |
| Ediciones de carácter normalizadas | 11/283 | 0/283 |
| Ediciones de palabra | 6/66 | 0/66 |
| Hojas recuperadas | 38/45 | 45/45 |
| Pares en orden | 38/44 | 44/44 |
| Anclajes sobre hojas esperadas | 25/45 | 45/45 |
| Recuperación CID exacta | 0/1 | 1/1 |
| Abstenciones geométricas | 0/11 | 1/12 |

Los localizadores anotados incluyen la estructura esperada, por lo que una línea con el mismo texto que un párrafo puede perder el punto de anclaje. Se detectaron los dos casos reservados del catálogo y el correo sintético sin marcar los cinco controles. La segunda pasada reutilizó cinco de seis extracciones. Un reintento después de cancelar reprodujo los shards y las particiones. La reparación usa un doble local de qpdf. En los cinco pares con etiqueta de duplicación determinada hubo dos aciertos positivos y ningún falso positivo. En búsqueda léxica se recuperaron 37 de 37 pares de referencia. No se modifica la política predeterminada.

Quedan pendientes material real autorizado, anotación independiente, criterios cuantitativos por categoría y decisión sobre motores. Las entradas diminutas no permiten extrapolar costes de escala.

### Verificación local y comparación opcional

Python 3.13.12 en Linux. Pasaron 261 pruebas de datos, 16 de contratos y 6 de fuentes constitucionales. Después de instrumentar los motivos de abstención se ejecutaron las 9 pruebas de `tests.data.test_benchmarks`, con un caso nuevo y ocho repetidos. Total de pruebas distintas superadas, 284. Pasaron la referencia histórica, la puerta sintética ordinaria, `uv lock --check --offline` y `git diff --check`.

En dos ejecuciones de `--backends` la puerta devolvió 1 por pérdidas de fidelidad. Se mantuvo el criterio de revisión. Se validó por separado el informe con 26 intentos adicionales sobre 13 páginas en 11 PDF. En la segunda ejecución ningún motor falló técnicamente.

| Política con comparación forzada | PDF positivos completos | Ediciones literales | Páginas con candidatos divergentes |
|---|---:|---:|---:|
| Estructura sin motor adicional, pypdf 7.1.0 | 10/10 | 0/189 | No aplica |
| Con pypdfium2 5.16.1 | 7/10 | 36/189 | 3/13 |
| Con pdfminer.six 20260107 | 6/10 | 65/189 | 5/13 |

Con pypdfium2 hubo ocho intentos fallidos en la primera ejecución. La causa no se registró entonces y no se reprodujo en la segunda. El caso de palabra partida perdió cobertura en ambas, y en la segunda también el compuesto y la capa duplicada. Con pdfminer.six se repitieron las pérdidas en columnas, rotación, compuesto y palabra partida, además de un texto inexacto en la capa duplicada. La abstención del selector por página puede ir seguida de recuperación de caracteres y no equivale necesariamente al rechazo de un documento. Mantener la comparación forzada desactivada por defecto.
