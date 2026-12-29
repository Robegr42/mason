"""Contratos documentales y extractores locales ligeros."""
from .document import (Block, Diagnostic, Document, ExtractionResult, ExtractionState,
                       Provenance, Severity, Source, derived_digest, stable_block_id)
from .registry import Extractor, ExtractorRegistry, FakeExtractor
from .evidence import resolve_span

__all__ = ["Block", "Diagnostic", "Document", "ExtractionResult", "ExtractionState",
           "Provenance", "Severity", "Source", "derived_digest", "stable_block_id", "Extractor",
           "ExtractorRegistry", "FakeExtractor", "resolve_span"]

from .ingestion import InventoryRequest, InventoryEntry, DispatchResult, inventory, dispatch

__all__ += ["InventoryRequest", "InventoryEntry", "DispatchResult", "inventory", "dispatch"]

from .extractors import (DocxExtractor, EpubExtractor, Fb2Extractor,
                         HtmlExtractor, MarkdownExtractor, OdtExtractor,
                         PdfExtractor, PlaintextExtractor, RecordsExtractor,
                         XhtmlExtractor, XmlExtractor)
__all__.extend(["DocxExtractor", "EpubExtractor", "Fb2Extractor", "HtmlExtractor",
                "MarkdownExtractor", "OdtExtractor", "PdfExtractor",
                "PlaintextExtractor", "RecordsExtractor", "XhtmlExtractor",
                "XmlExtractor"])


from .config import (CONFIG_SCHEMA_VERSION, ExtractionConfig, HtmlExtractionConfig,
                     IngestionConfig, KnowledgeSourceConfig,
                     MarkdownExtractionConfig, OutputConfig, PdfExtractionConfig,
                     PermissionsPolicy, PipelineConfig, ProjectConfig,
                     RecordsExtractionConfig, ViewsConfig, XmlExtractionConfig,
                     XmlFieldConfig,
                     load_config_data, load_config_yaml)
from .exporters import (ALLOWED_SPLITS, DocumentView, JsonlExporter,
                        MARKDOWN_VIEW_FORMAT, MARKDOWN_VIEW_VERSION,
                        MULTIBLOCK_TEXT_RECORD_SCHEMA_VERSION, ShardArtifact,
                        SUPPORTED_TEXT_RECORD_SCHEMA_VERSIONS, TEXT_FORMATS,
                        TEXT_RECORD_SCHEMA_VERSION, TXT_VIEW_FORMAT,
                        TXT_VIEW_VERSION, VIEW_SCHEMA_VERSION,
                        build_text_record, document_plain_text,
                        encode_text_record, iter_jsonl_records,
                        render_document_markdown, render_document_txt,
                        render_document_view, source_ref_from_snapshot,
                        validate_text_record, verify_document_view)
from .pipelines import PipelineResult, SplitAssignment, run_pipeline, run_pipeline_yaml
from .reports import (DOCUMENT_IR_MANIFEST_REL, DOCUMENTS_REPORT_REL,
                      DIAGNOSTICS_REPORT_REL, RUN_REPORT_REL,
                      TRAINING_CORPUS_MANIFEST_REL, DocumentIRManifest,
                      DocumentIRManifestEntry, RunReport, TrainingCorpusManifest,
                      load_document_ir_manifest, load_report_entries,
                      load_run_report, load_training_corpus_manifest, verify_run,
                      verify_document_ir_manifest,
                      verify_training_corpus_manifest,
                      write_training_corpus_manifest,
                      write_document_ir_manifest)
from .sources import SNAPSHOT_REF_SCHEMA_VERSION, SnapshotRef, SnapshotStore
from .normalization import (CONSERVATIVE_PROFILE, NORMALIZATION_REPORT_SCHEMA_VERSION,
                            NORMALIZATION_RULES, NORMALIZATION_VERSION,
                            SUPPORTED_PROFILES, NormalizationBlockProfile,
                            NormalizationChange, NormalizationReport,
                            NormalizationResult, normalize_document,
                            profile_for_kind, rules_digest, rules_metadata)
from .quality import (QUALITY_DECISION_CODES, QUALITY_DECISIONS,
                      QUALITY_REPORT_SCHEMA_VERSION, QualityReport,
                      evaluate_quality, measure_document)

__all__ += [
    "CONFIG_SCHEMA_VERSION", "ExtractionConfig", "HtmlExtractionConfig",
    "IngestionConfig", "KnowledgeSourceConfig", "MarkdownExtractionConfig",
    "OutputConfig", "PdfExtractionConfig",
    "PermissionsPolicy", "PipelineConfig", "ProjectConfig",
    "RecordsExtractionConfig", "ViewsConfig", "XmlExtractionConfig",
    "XmlFieldConfig",
    "load_config_data", "load_config_yaml", "ALLOWED_SPLITS", "DocumentView",
    "JsonlExporter", "MARKDOWN_VIEW_FORMAT", "MARKDOWN_VIEW_VERSION",
    "MULTIBLOCK_TEXT_RECORD_SCHEMA_VERSION", "ShardArtifact",
    "SUPPORTED_TEXT_RECORD_SCHEMA_VERSIONS", "TEXT_FORMATS",
    "TEXT_RECORD_SCHEMA_VERSION", "TXT_VIEW_FORMAT", "TXT_VIEW_VERSION",
    "VIEW_SCHEMA_VERSION", "build_text_record", "document_plain_text",
    "encode_text_record", "iter_jsonl_records", "render_document_markdown",
    "render_document_txt", "render_document_view", "source_ref_from_snapshot",
    "validate_text_record", "verify_document_view",
    "PipelineResult", "SplitAssignment", "run_pipeline", "run_pipeline_yaml",
    "DOCUMENT_IR_MANIFEST_REL", "DOCUMENTS_REPORT_REL", "DIAGNOSTICS_REPORT_REL",
    "RUN_REPORT_REL", "TRAINING_CORPUS_MANIFEST_REL", "DocumentIRManifest",
    "DocumentIRManifestEntry", "RunReport", "TrainingCorpusManifest",
    "load_document_ir_manifest", "load_report_entries", "load_run_report",
    "load_training_corpus_manifest", "verify_run", "verify_document_ir_manifest",
    "verify_training_corpus_manifest", "write_training_corpus_manifest",
    "write_document_ir_manifest", "SNAPSHOT_REF_SCHEMA_VERSION", "SnapshotRef",
    "SnapshotStore", "CONSERVATIVE_PROFILE", "NORMALIZATION_REPORT_SCHEMA_VERSION",
    "NORMALIZATION_RULES", "NORMALIZATION_VERSION", "SUPPORTED_PROFILES",
    "NormalizationBlockProfile", "NormalizationChange", "NormalizationReport",
    "NormalizationResult", "normalize_document", "profile_for_kind",
    "rules_digest", "rules_metadata", "QUALITY_DECISION_CODES",
    "QUALITY_DECISIONS", "QUALITY_REPORT_SCHEMA_VERSION", "QualityReport",
    "evaluate_quality", "measure_document",
]
