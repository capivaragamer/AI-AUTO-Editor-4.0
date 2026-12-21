# AI Auto Editor — Capivara Sulista (clean-room rewrite)

Aplicativo local de edição de gameplays para Windows 11. Esta branch é uma reconstrução integral: a árvore de código foi criada do zero e não contém dependências dos módulos Python antigos.

## Estado real da implementação

**Versão:** 5.0.0.dev0  
**Branch:** `rebuild/clean-room`  
**Estado:** núcleo de domínio, edição, persistência, ingestão de mídia, interface inicial e fusão de evidências implementados. Ainda não é um editor completo nem um executável.

Já existe:
- Projeto, faixas e clips imutáveis com validação de intervalos e sobreposições.
- Operações de adicionar, mover, remover, aparar e dividir clips.
- Undo/redo transacional por snapshots.
- Timeline Qt inicial com seleção, playhead, arraste para mover e aparar, divisão e atalhos de undo/redo.
- Painel inicial de preview com QMediaPlayer/QVideoWidget, áudio, seek e navegação para a origem do clipe selecionado (validação real de codecs pendente).
- Importação local de áudio/vídeo com ffprobe, fingerprint de conteúdo e deduplicação.
- Biblioteca de mídia e projetos persistidos em SQLite; restauração do projeto salvo mais recente.
- Base de fusão multimodal conservadora para eventos de gameplay, sem classificar fala ou música genérica como ação e bloqueando falsos positivos fortes de loading/menu.
- CI em Windows com Python 3.12, PySide6 real, compilação e pytest.

Ainda falta:
- Validação do preview Qt Multimedia com arquivos reais, codecs diferentes e sincronização de áudio/vídeo.
- Render/export FFmpeg com NVENC e fallback, incluindo verificação de saída.
- Timeline completa com multisseleção, zoom, scroll refinado, ripple, transições e edição avançada.
- Extratores reais de áudio/visão, adaptadores e downloads dos modelos de IA.
- Montagem automática baseada em evidências e histórico anti-repetição.
- Avaliação com vídeos reais, testes no PC RTX 3070 e instalador Windows.

## Ambiente de desenvolvimento

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -e ".[dev]"
python -m pytest -v
python -m capivara_editor
```

## Regras da reconstrução

1. Nenhum módulo da implementação antiga pode ser importado, copiado ou adaptado.
2. Cada subsistema deve ter contratos claros e testes antes da integração.
3. Não declarar modelo, GPU ou NVENC funcional sem execução real e medição.
4. Falhas de backend devem ser visíveis; nunca mascaradas como sucesso.
5. Preservar edição local, montagem automática editável, timeline multifaixas, áudio, projetos e interface escura azul-marinho.
6. Registrar decisões, testes, SHA e pendências em `docs/CHECKPOINT_BASE_PROJETO.txt`.
