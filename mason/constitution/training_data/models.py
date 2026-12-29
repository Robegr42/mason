"""Immutable training candidates for local interchange v1."""
from dataclasses import dataclass

from mason.contracts.canonical import canonical_json_bytes, parse_json_object, sha256_bytes
from ..core.fields import require_hash, require_id, require_text, require_token
from .format import validate_record


@dataclass(frozen=True, slots=True)
class TrainingExampleCandidate:
    canonical: bytes

    def __post_init__(self):
        if type(self.canonical) is not bytes:
            raise ValueError('canonical bytes required')
        data = parse_json_object(self.canonical)
        keys = {'record_type','schema_version','project_id','candidate_id','author_id','kind','split',
                'release_id','release_digest','dataset_id','dataset_digest','case_revision_id','case_digest',
                'family_id','scenario_id','group_digest','source_refs','origin','preference_dataset_id',
                'preference_dataset_digest','preference_pair_id','preference_pair_digest','annotation_id','annotation_digest',
                'chosen_response_id','rejected_response_id','generation', 'record'}
        if (set(data) != keys or canonical_json_bytes(data) != self.canonical or
                data['record_type'] != 'training_example_candidate' or data['schema_version'] != '1.0' or
                data['split'] != 'train' or data['kind'] not in ('sft','preferences') or
                data['origin'] not in ('human','ai','synthetic_fixture')):
            raise ValueError('invalid training candidate')
        for key in ('project_id','candidate_id','author_id','release_id','dataset_id','case_revision_id','family_id','scenario_id'):
            require_id(data[key],key)
        for key in ('release_digest','dataset_digest','case_digest','group_digest'):
            require_hash(data[key],key)
        refs = data['source_refs']
        if type(refs) is not list or not refs or any(type(ref) is not list or len(ref) != 3 for ref in refs):
            raise ValueError('source lineage required')
        if refs != sorted(refs) or len({tuple(ref) for ref in refs}) != len(refs):
            raise ValueError('source lineage must be sorted and unique')
        for source_id, revision, digest in refs:
            require_id(source_id,'source_id'); require_id(revision,'source_revision'); require_hash(digest,'source_digest')
        preference_fields = ('preference_dataset_id','preference_dataset_digest','preference_pair_id','preference_pair_digest',
                             'annotation_id','annotation_digest','chosen_response_id','rejected_response_id')
        generation = data['generation']
        if data['kind'] == 'preferences' and generation is None:
            require_id(data['preference_dataset_id'],'preference_dataset_id')
            require_id(data['annotation_id'],'annotation_id')
            require_hash(data['preference_dataset_digest'],'preference_dataset_digest')
            require_hash(data['annotation_digest'],'annotation_digest')
            require_id(data['preference_pair_id'],'preference_pair_id'); require_hash(data['preference_pair_digest'],'preference_pair_digest')
            require_id(data['chosen_response_id'],'chosen_response_id'); require_id(data['rejected_response_id'],'rejected_response_id')
            if data['chosen_response_id']==data['rejected_response_id']: raise ValueError('response ids must differ')
        elif any(data[key] is not None for key in preference_fields):
            raise ValueError('generated or SFT data cannot reference a preference annotation')
        if generation is not None:
            required = {'generation_id','run_id','provider_id','model_id','model_revision','template_id','template_version','template_digest','initial_response','critique','revision','negative','usage','judge_run_id','judge_usage','judgment_id','judgment_digest','output_digest'}
            if type(generation) is not dict or set(generation) != required or type(generation['usage']) is not dict:
                raise ValueError('invalid generation lineage')
            for key in ('generation_id','run_id','template_id','judgment_id','judge_run_id'):
                require_id(generation[key],key)
            for key in ('provider_id','model_id','model_revision'): require_token(generation[key],key)
            for key in ('judgment_digest','output_digest','template_digest'): require_hash(generation[key],key)
            if type(generation['judge_usage']) is not dict: raise ValueError('invalid judge usage')
            for key in ('template_version','initial_response','critique','revision'):
                require_text(generation[key],key,max_length=100000)
            if generation['negative'] is not None:
                require_text(generation['negative'],'negative',max_length=100000)
            if data['origin'] not in ('ai','synthetic_fixture'):
                raise ValueError('generated candidate requires generated origin')
        validate_record(data['record'],data['kind'])

    @classmethod
    def from_dict(cls, value):
        return cls(canonical_json_bytes(value))

    def to_dict(self):
        return parse_json_object(self.canonical)

    @property
    def digest_sha256(self):
        return sha256_bytes(self.canonical)

    @property
    def author_id(self):
        return self.to_dict()['author_id']


@dataclass(frozen=True, slots=True)
class TrainingDatasetManifest:
    canonical: bytes

    def __post_init__(self):
        if type(self.canonical) is not bytes:
            raise ValueError('canonical bytes required')
        data = parse_json_object(self.canonical)
        keys = {'record_type','schema_version','project_id','dataset_id','author_id','release_id',
                'release_digest','policy_digest','run_id','status','entries','exclusions','screenings','counts','config'}
        if (set(data) != keys or canonical_json_bytes(data) != self.canonical or
                data['record_type'] != 'training_dataset_manifest' or data['schema_version'] != '1.0' or
                data['status'] != 'validated'):
            raise ValueError('invalid training manifest')
        for key in ('project_id','dataset_id','author_id','release_id','run_id'):
            require_id(data[key],key)
        for key in ('release_digest','policy_digest'):
            require_hash(data[key],key)
        entries=data['entries']; exclusions=data['exclusions']
        if type(entries) is not list or not entries or type(exclusions) is not list:
            raise ValueError('invalid training manifest entries')
        seen=set(); counts={}
        for entry in entries:
            if type(entry) is not dict or set(entry) != {'candidate_id','candidate_digest','review_id','review_digest','kind','origin','split'}:
                raise ValueError('invalid manifest entry')
            for key in ('candidate_id','review_id'): require_id(entry[key],key)
            for key in ('candidate_digest','review_digest'): require_hash(entry[key],key)
            if entry['candidate_id'] in seen or entry['split'] != 'train' or entry['kind'] not in ('sft','preferences') or entry['origin'] not in ('human','ai','synthetic_fixture'):
                raise ValueError('invalid entry identity or split')
            seen.add(entry['candidate_id'])
            for key in (f"kind:{entry['kind']}", f"origin:{entry['origin']}"):
                counts[key] = counts.get(key,0)+1
        for exclusion in exclusions:
            if type(exclusion) is not dict or set(exclusion) != {'candidate_id','code'}:
                raise ValueError('invalid exclusion')
            require_id(exclusion['candidate_id'],'candidate_id')
            require_text(exclusion['code'],'code',max_length=100)
            if exclusion['candidate_id'] in seen:
                raise ValueError('candidate repeated in manifest')
            seen.add(exclusion['candidate_id'])
            key='excluded:'+exclusion['code']; counts[key]=counts.get(key,0)+1
        if type(data['screenings']) is not list: raise ValueError('invalid screening reports')
        screen_ids=set()
        for screen in data['screenings']:
            if type(screen) is not dict or set(screen)!={'dataset_id','dataset_digest','items'} or type(screen['items']) is not list:
                raise ValueError('invalid screening report')
            require_id(screen['dataset_id'],'screen dataset_id'); require_hash(screen['dataset_digest'],'screen dataset_digest')
            if screen['dataset_id'] in screen_ids: raise ValueError('duplicate screening dataset')
            screen_ids.add(screen['dataset_id']); refs=set()
            for item in screen['items']:
                if type(item) is not dict or set(item)!={'annotation_ref','code'}: raise ValueError('invalid screening item')
                require_id(item['annotation_ref'],'annotation_ref'); require_text(item['code'],'code',max_length=100)
                if item['annotation_ref'] in refs: raise ValueError('duplicate screening annotation')
                refs.add(item['annotation_ref'])
                key='screen:'+item['code']; counts[key]=counts.get(key,0)+1
        if (type(data['counts']) is not dict or any(type(value) is not int or value < 0 for value in data['counts'].values()) or
                data['counts'] != counts or type(data['config']) is not dict or
                set(data['config']) != {'schema','split','compatible_with_mason'} or
                data['config']['schema'] != '1.0' or data['config']['split'] != 'train' or
                data['config']['compatible_with_mason'] is not False):
            raise ValueError('invalid manifest counts or configuration')

    @classmethod
    def from_dict(cls, value):
        return cls(canonical_json_bytes(value))

    def to_dict(self):
        return parse_json_object(self.canonical)

    @property
    def digest_sha256(self):
        return sha256_bytes(self.canonical)

    @property
    def author_id(self):
        return self.to_dict()['author_id']
