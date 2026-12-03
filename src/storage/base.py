"""Contrato mínimo de um armazenamento do acervo."""

from abc import ABC, abstractmethod


class StorageProvider(ABC):
    """Operações esperadas pelo serviço do acervo (ver LocalFolderStorage)."""
    @abstractmethod
    def list_tccs(self): ...

    @abstractmethod
    def refresh(self): ...

    @abstractmethod
    def add_tcc(self, source, **data): ...

    @abstractmethod
    def update_tcc(self, tcc): ...

    @abstractmethod
    def open_document(self, tcc): ...

    @abstractmethod
    def get_document_source(self, tcc): ...

    @abstractmethod
    def list_courses(self): ...

    @abstractmethod
    def add_course(self, name): ...
