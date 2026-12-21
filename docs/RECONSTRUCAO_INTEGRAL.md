# Reconstrução integral — AI Auto Editor 4.0

Status: planejamento técnico ativo; nenhuma funcionalidade existente foi removida.
Branch: `rebuild/full-architecture`
Base preservada: `c8085b5b1410b9af759aa4efd472c19430d0a4c6`

## Objetivo

Reconstruir a arquitetura para que os módulos compartilhem contratos explícitos, tenham uma única fonte da verdade e possam ser testados em isolamento e em conjunto. A reconstrução não é uma reescrita cega de arquivos: cada substituição exige mapeamento de consumidores, migração compatível e testes de regressão.

## Regras que impedem repetir os erros anteriores

1. Não criar uma segunda implementação paralela de projeto, timeline, análise, áudio ou render.
2. Não mudar assinatura pública sem localizar todos os chamadores e atualizar os testes de contrato.
3. Não deixar UI, IA, prévia e render manterem cópias próprias do estado do projeto.
4. Não esconder falhas com `except: pass`, fallback silencioso ou testes que apenas verificam que a janela abriu.
5. Não executar modelos pesados simultaneamente na GPU sem orçamento explícito de VRAM e política de exclusão/evicção.
6. Não considerar heurísticas de movimento, energia ou cortes como prova semântica de combate, explosão, kill ou humor.
7. Não otimizar removendo recursos, precisão, validação ou logs.
8. Não substituir testes Qt reais por stubs. Stubs podem complementar, nunca aprovar a integração.
9. Toda operação longa precisa de cancelamento, timeout, progresso, logs e limpeza determinística.
10. Toda alteração de persistência precisa de migração testada e compatibilidade com projetos existentes.

## Contratos centrais obrigatórios

### Projeto e edição
- `editor.model.Project` permanece como fonte única da verdade durante a migração.
- Tempo de montagem e tempo da mídia original permanecem distintos e quantizados por uma base de tempo racional.
- Toda mutação passa por uma operação transacional validada; undo/redo deve restaurar exatamente o estado anterior.
- Timeline, IA, preview e render recebem o mesmo modelo ou snapshots imutáveis versionados; não mantêm estado concorrente.

### Mídia
- Um único serviço de probe normaliza metadados, timebase, FPS variável, rotação, streams e offset A/V.
- Fingerprint e cache devem incluir versão do algoritmo, parâmetros e versão do modelo quando aplicável.
- Arquivos originais são somente leitura; proxies, PCM, thumbnails e temporários ficam em cache gerenciado.

### Análise e modelos
- Cada backend implementa uma interface comum: identificação/versão, disponibilidade, warmup, inferência, cancelamento, dispositivo, precisão, latência, VRAM, evidências e erro estruturado.
- Resultados usam um esquema comum com classe, intervalo temporal, confiança calibrada, evidências e proveniência do modelo.
- Resultados negativos (menu, loading, pausa, música, fala sem ação) também são evidências de exclusão.
- Modelos pesados são carregados sob demanda, um de cada vez quando necessário, com OOM controlado e fallback explícito.
- Modelos candidatos só entram na distribuição depois de benchmark com o mesmo conjunto rotulado; nome ou tamanho não provam qualidade.

### Montagem
- O planejador recebe apenas momentos validados e evidências, aplica duração, diversidade, continuidade, preferências e histórico.
- Cada plano é determinístico com seed registrada, auditável e aplicado em uma transação única.
- Um clipe rejeitado pelo usuário não deve reaparecer como recomendação equivalente sem nova evidência/ação explícita.

### Áudio, preview e render
- Um único caminho de mixagem define ganho, fades, ducking e sincronização para preview e export.
- Preview e export compartilham a mesma geometria e semântica de composição.
- Cada segmento renderizado registra FPS/timebase, PTS, duração, frames, codec e hash; concatenação valida continuidade antes de concluir.
- NVENC/NVDEC só são declarados ativos após sondas reais; falha de hardware tem fallback registrado, nunca sucesso falso.

### Interface e concorrência
- Widgets apresentam estado e enviam comandos; regras de negócio ficam fora da UI.
- Trabalho pesado nunca bloqueia a thread Qt.
- Sinais/retornos são entregues na thread correta; cancelamento encerra subprocessos e libera arquivos/recursos.
- A identidade visual atual azul-marinho, páginas e recursos são preservados durante a migração.

## Ordem de execução

1. Inventariar todos os arquivos executáveis, módulos, pontos de entrada, dependências, imports, símbolos públicos e consumidores.
2. Gerar mapa de dependências e relatório de duplicações reais (hash idêntico, definições repetidas, lógica semanticamente duplicada). Não classificar nomes parecidos como duplicata sem prova.
3. Congelar contratos atuais com testes de caracterização para projetos, timeline, montagem, áudio, preview, export e UI.
4. Corrigir primeiro defeitos de arquitetura comprovados e criar interfaces compartilhadas onde existe duplicação real.
5. Migrar um subsistema por vez, mantendo adaptadores temporários e removendo-os somente após todos os consumidores migrarem.
6. Executar testes unitários, propriedades/invariantes, integração com FFmpeg real, Qt real, testes de cancelamento, projetos legados e build Windows.
7. Comparar desempenho antes/depois em métricas equivalentes; aceitar otimização somente sem regressão funcional ou de qualidade.
8. Publicar executável portátil e logs de diagnóstico como artefatos da branch. Não fazer merge nem alterar `main` sem autorização.

## Critérios de aceite

- Todos os imports locais resolvem e não há ciclos arquiteturais não intencionais.
- Não há definições duplicadas conflitantes nem implementações paralelas de estado.
- Projetos existentes abrem, salvam e reabrem sem perda.
- Operações de edição, undo/redo, seleção, arraste, aparo e múltiplas faixas passam em Qt real.
- Análise distingue gameplay de loading/menu e separa música, fala e efeitos em conjunto de validação rotulado; métricas e limitações são reportadas.
- Montagem automática não seleciona loading/menu como ação sem evidência semântica suficiente e respeita histórico/diversidade.
- Preview e export apresentam os mesmos cortes, transformações, sincronização e mixagem.
- Export passa em testes de movimento contínuo, timestamps, áudio e reprodução de arquivos VFR e CFR.
- Falhas de modelo, GPU, FFmpeg, disco, cancelamento e banco são recuperáveis e diagnosticáveis.
- Build Windows produz pacote executável; Qt real e smoke test do pacote passam.
- Nenhuma etapa é marcada como aprovada sem log/artefato que comprove o resultado.

## Limites da validação remota

GitHub Actions pode validar o ambiente Windows do runner, mas não substitui a validação final no PC com RTX 3070, drivers, gravações OBS e modelos efetivamente instalados. Essa validação será identificada separadamente, sem alegar que foi feita quando não foi.

## Regra de segurança da migração

A branch `main` permanece intacta. A branch desta reconstrução mantém o snapshot original e a migração será feita em commits pequenos, revisáveis e reversíveis. Nenhum arquivo ou funcionalidade será removido apenas para reduzir contagem de código.
