---
type: brief
status: template
created: 2026-09-17
updated: 2026-09-17
tags: [get-brolls, brief, intake]
---

# Brief do vídeo

Copie para o projeto com o `init-brief --project ./video-01` do getbrolls, ou deixe o agente preencher pela entrevista de `/get-brolls:get-brolls-brief`. Edite só o bloco JSON abaixo: ele é lido pelo CLI, sem executar código. O `RULES.md` guarda as suas regras permanentes; este arquivo guarda **este** vídeo. Depois de editar, rode `brief --validate --project ...`.

```json
{
  "version": 1,
  "video": {
    "title": "Café coado sem segredo",
    "objective": "Provar que dá para fazer um café bom em três minutos",
    "audience": "Quem toma café de cápsula e nunca usou coador",
    "delivery": {
      "format": "reels",
      "duration_s": 30,
      "platform": "instagram"
    }
  },
  "rights": {
    "posture": "per_item_evidence",
    "stock_allowed": false,
    "notes": "Só material gravado por nós ou com licença conferida."
  },
  "defaults": {
    "allowed_sources": [
      "local",
      "youtube",
      "commons"
    ],
    "intent": "literal",
    "duration_hint_s": 4,
    "stock": false
  },
  "beats": [
    {
      "id": "c02",
      "target": "cápsulas de café usadas numa pia",
      "narration": "Cada cápsula custa caro e vira lixo em trinta segundos.",
      "duration_hint_s": 4.0
    },
    {
      "id": "c03-a",
      "target": "água quente caindo no coador de pano",
      "narration": "Três minutos, água quase fervendo e pó moído na hora.",
      "duration_hint_s": 4.0
    },
    {
      "id": "abertura",
      "narration": "Você não precisa de máquina para tomar um café bom.",
      "target": "Xícara fumegando na mesa",
      "queries": [
        "xícara de café fumegando"
      ],
      "notes": "Precisa parecer manhã, com luz de janela.",
      "blocked_reason": null
    },
    {
      "id": "passo-a-passo",
      "narration": null,
      "target": "Mão moendo grãos num moedor manual",
      "queries": [
        "moer café em casa"
      ],
      "allowed_sources": [
        "youtube",
        "local"
      ],
      "notes": null,
      "blocked_reason": null
    },
    {
      "id": "encerramento",
      "narration": "Agora é com você.",
      "target": "Garrafa térmica cheia ao lado do pão",
      "queries": [],
      "notes": null,
      "blocked_reason": null
    }
  ]
}
```

## O que você decide

- `video.title` e `video.objective`: obrigatórios. São a primeira pergunta da entrevista e o critério pelo qual cada beat é julgado.
- `video.delivery.format`: `native`, `reels` (9:16) ou `horizontal` (16:9). Se divergir de `video_format` no RULES.md, o `brief` avisa em `conflicts` — não é erro fatal, mas alguém precisa escolher antes de coletar.
- `rights.posture`: `per_item_evidence` (você confere fonte por fonte) ou `user_declaration`. O segundo exige nome e declaração já preenchidos no RULES.md; sem isso o `brief` recusa.
- `rights.stock_allowed`: se banco genérico (Pexels/Pixabay) pode entrar neste vídeo. O padrão é `false`: material literal primeiro.
- `defaults`: o que vale para todo beat que não disser o contrário — `allowed_sources`, `intent`, `duration_hint_s` e `stock`.
- `beats[]`: um por trecho, na ordem do vídeo.
  - `id`: de 1 a 40 caracteres em letras minúsculas, números e hífen. Ele vira o `--shot` do candidato, e é por ele que o beat e o material se encontram. Único no arquivo.
  - `narration`: a fala literal do trecho, ou `null`. Vai inteira para `preview --narration`.
  - `target`: obrigatório. O que precisa aparecer na tela.
  - `intent`: `literal` (entidade nomeada) ou `illustrative` (ideia genérica).
  - `allowed_sources`: subconjunto de `youtube`, `instagram`, `tiktok`, `pexels`, `pixabay`, `commons`, `nasa`, `local`.
  - `stock`: `true` exige pelo menos um banco em `allowed_sources`; `false` proíbe `pexels`/`pixabay` na lista. As duas incoerências são erro, não aviso.
  - `duration_hint_s`: entre 0,5 e 120 segundos, ou `null`. É sugestão de duração, não corte automático.
  - `queries`: buscas que já funcionaram neste beat; a primeira vira a query do `search` sugerido.
  - `blocked_reason`: texto ou `null`. Preenchido quando o beat depende de um fato que só a pessoa tem (a empresa, a data, o link da página, um arquivo dela). Beat travado sai das duas contas — não é `covered` nem `missing`, aparece em `blocked` — e `status.summary.do` vira pergunta para a pessoa, com `blocking_human: true`. Enquanto ele estiver preenchido, a skill não busca material para esse trecho: escolher uma imagem aproximada ali seria preencher buraco, que é justamente o que ela não faz. Apague a chave (ou volte para `null`) quando a resposta chegar.
- `coverage` do `brief` (e `summary.brief` do `status`) somam `covered + missing + blocked = beats`. `covered` conta só beat com pelo menos um candidato **não rejeitado**: quando todos os candidatos do trecho foram descartados, ele volta para `missing`.
- Chaves desconhecidas são ignoradas: dá para anotar o que quiser sem quebrar a leitura.

## Como o brief vira comando

O `brief --project ...` devolve `summary` primeiro (uma linha, os problemas e o próximo passo), depois cada beat com `resolved` (defaults já aplicados), `commands` (`search`, `resolve` e `preview` prontos, com `--shot`, `--intent` e `--narration`) e `candidates` (o que já foi registrado com aquele `--shot`). Beat que só aceita Instagram, TikTok ou material próprio não tem busca por API: no lugar do `search` vem um `note` dizendo para achar a URL no navegador e usar o `resolve`, e o `status` para no degrau `brief-resolve`, com o `resolve --url URL_PUBLICA --shot <beat>` (ou `--file ARQUIVO`) pronto para a pessoa trazer o link ou o arquivo. Quando o `search --shot` sugerido termina vazio, o projeto guarda isso (`empty_searches` no `manifest.json`) e o comando seguinte, no `brief` e no `status`, passa para a próxima fonte permitida (pulando a que falta chave de API) e depois para a próxima busca de `queries` — uma busca nova vale acrescentada no começo ou no fim da lista. Com todas vazias, `commands` do beat perde o `search` e o `note` explica o que aconteceu; o `status`, depois de levar os itens já aprovados até a entrega, para no degrau `brief-exhausted` (sem comando) e pergunta à pessoa se amplia a busca (`queries`), as fontes (`allowed_sources`), traz material próprio ou tira o beat — nunca repete o comando que já voltou vazio. Se o beat também aceita fonte sem busca por API, a frase diz "as fontes que consigo pesquisar" e mostra o `resolve --url`/`--file` dela. Se só sobrarem fontes sem chave de API, o degrau é `brief-unavailable`, que diz qual chave configurar. `--beat ID` mostra um beat só; `--validate` só confere o arquivo e, quando sobra algo para resolver, não chama o brief de válido. Nenhum outro comando passa a exigir BRIEF.md: ele orienta a coleta, não a bloqueia. A única trava vale para quem liga a busca a um beat: `search --shot <beat.id>` só consulta as fontes de `allowed_sources` daquele beat — `--provider` fora da lista é recusado com a lista certa, e `--provider auto` fica dentro dela. `--shot` que não é beat do brief, brief ausente ou brief inválido seguem sem essa conferência.

`GB_BRIEF_FILE` aponta para outro arquivo quando o brief não mora na pasta do projeto.
