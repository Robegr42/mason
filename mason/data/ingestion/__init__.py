"""Inventario local sin extracción de documentos."""
from .scanner import InventoryRequest, InventoryEntry, DispatchResult, inventory, dispatch

__all__ = ['InventoryRequest', 'InventoryEntry', 'DispatchResult', 'inventory', 'dispatch']
