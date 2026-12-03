"""Extração de metadados acadêmicos em etapas.

1. ``layout``    — lê linhas visuais (texto, página, posição, fonte) de PDF/DOCX.
2. ``classify``  — reconhece o que uma linha parece ser (instituição, nome, data...).
3. ``structure`` — identifica o papel das páginas (capa, folha de rosto, resumo...)
                   e agrupa linhas próximas em blocos.
4. ``fields``    — gera candidatos por campo e escolhe com base em evidências.

O serviço público continua em ``src.services.metadata_extraction_service``.
"""
