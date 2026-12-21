# AI Auto Editor — reconstrução clean-room

Aplicativo local de edição de gameplays para Windows 11, com interface PySide6, análise multimodal de mídia, montagem automática revisável, timeline manual e exportação FFmpeg/NVENC.

## Estado

Esta branch inicia uma implementação nova. Nenhum módulo Python da implementação anterior é importado ou reutilizado. O código antigo poderá ser consultado apenas como referência de requisitos e comportamento esperado.

**Estado atual: fundação do projeto. Ainda não é um editor funcional nem um executável.**

## Ambiente-alvo

- Windows 11 x64; Python 3.12.
- PySide6/Qt 6.
- FFmpeg/ffprobe; NVENC quando disponível, com fallback explícito.
- NVIDIA RTX 3070 8 GB como alvo de aceleração local.
- Modelos descarregados sob demanda, com versões, hashes e licença registrados.

## Desenvolvimento

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -e ".[dev]"
python -m pytest
python -m capivara_editor
```

## Regras da reconstrução

1. Implementar uma função por vez, com contrato e testes antes de avançar.
2. Nenhum módulo antigo é dependência da nova arquitetura.
3. Não declarar integração de modelo, aceleração GPU, NVENC ou teste Windows sem evidência executada.
4. Falhas de backend devem ser visíveis; nunca mascaradas como sucesso.
5. Preservar os requisitos de interface escura azul-marinho, timeline multifaixas, preview, áudio, projetos, histórico e montagem editável.
6. Registrar progresso incremental nos arquivos `docs/checkpoints/`.
