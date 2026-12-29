"""Local training-data contracts; importing this package never loads a model."""

from .format import read_record, write_record

__all__ = ('read_record', 'write_record')
