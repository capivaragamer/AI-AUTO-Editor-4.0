# AI Auto Editor — Capivara Sulista (clean-room rewrite)

Aplicativo local de edição de gameplays para Windows 11. Esta branch é uma reconstrução integral: a árvore de código foi criada do zero e não contém dependências dos módulos Python antigos.

## Estado real da implementação

**Versão:** 5.0.0.dev0  
**Branch:** `rebuild/clean-room`  
**Estado:** núcleo de domínio, edição, persistência, importação, timeline Qt, preview por renderização e motor de exportação estão implementados em nível inicial. Ainda não é um editor completo nem um executável.

Já existe:
- Projeto, faixas e clipes imutáveis com validação de intervalos e sobreposições.
- Operações transacionais para adicionar, mover, remover, aparar e dividir clipes, com undo/redo.
- Timeline Qt com seleção, playhead, drag para mover/aparar e atalhos.
- Preview de clipe com QMediaPlayer, áudio, seek e seek pendente até o carregamento do arquivo.
- Geração de prévia da timeline completa em baixa resolução, em segundo plano, com seek pelo playhead.
- Importação local com ffprobe, fingerprint de conteúdo e deduplicação.
- Persistência SQLite de projetos e biblioteca; migração para guardar se o vídeo possui áudio, mantendo compatibilidade com projetos e bancos anteriores.
- Renderização FFmpeg com composição de faixas de vídeo, fundo preto em lacunas, recortes, velocidade, áudio original do gameplay e faixas de áudio adicionais.
- Exportação MP4 em segundo plano, cancelável, com NVENC e fallback para libx264, verificação da saída e publicação atômica do arquivo.
- Fusão conservadora de evidências para combate, kills, explosões, aeronaves, colisões e humor; música/fala genérica não bastam para classificar ação.
- CI em Windows com Python 3.12, PySide6, FFmpeg, compilação e testes de integração com mídia gerada.

## Validação observada

- Run `50719993228`: 40 testes aprovados, incluindo exportação real FFmpeg com vídeo e áudio.
- Run `50720243367`: 43 testes aprovados, incluindo integração FFmpeg e interações da timeline.
- Runs `50720384503` e `50720429237`: validação das últimas alterações de prévia completa em andamento.
- Um run anterior falhou em um teste do worker porque verificava FFmpeg antes de validar um projeto vazio. A ordem foi corrigida e os runs posteriores passaram.

CI remoto não substitui o teste no PC real com Windows 11, RTX 3070 e os vídeos do usuário. A presença de NVENC no FFmpeg não comprova que a aceleração está funcionando no PC de destino.

## Ainda falta

- Validar reprodução real de diferentes codecs no backend Qt Multimedia do Windows.
- Testar NVENC real na RTX 3070, medir uso de GPU/VRAM e validar fallback.
- Timeline avançada: multisseleção, zoom, ripple, transições, keyframes e controles completos de faixas.
- Extratores reais de áudio/visão e adaptadores dos modelos locais.
- Download/gestão dos modelos e avaliação de compatibilidade com 8 GB de VRAM.
- Montagem automática final, diversidade e histórico anti-repetição.
- Testes com gameplays reais, instalador e executável Windows.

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
