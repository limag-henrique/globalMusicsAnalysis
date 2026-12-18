# Direitos de letras para Vertex: fontes, limites e rota de licença — 2026-12-01

## Escopo e estado local

Revisei os recibos locais de direitos e intake. O audit de 26/11 relata 0 perfis, 0 grants e 0 de 204 itens do funil com direitos comprovados; a auditoria de intake de 25/11 não encontrou lote recém-autorizado nem entrega de licença itemizada. A autorização local para preparação não concede direitos sobre letras. [Audit local](../outputs/dot-local-lyric-rights-audit-20261126-v1/checkpoint.md) · [Intake de lote licenciado](../outputs/dot-licensed-batch-intake-20261125-v1/checkpoint.md)

**Resultado para a meta de 70 mil+:** as páginas públicas examinadas não demonstram, para nenhum dos três provedores, licença geral para baixar texto integral, mantê-lo no corpus local e enviá-lo a um processador de IA externo. Nenhum lote revisado pode ser contado como licenciado/Vertex-ready com base apenas em acesso à API, termos de exibição ou autorização local.

## Permissões verificadas nas fontes públicas

- **LyricFind:** publica uma rota de parceria para licenciar letras e monetizá-las em plataformas; seus materiais orientam titulares/publicadoras a registrar repertório e oferecem suporte a submissões em lote. O contato de vendas é `sales@lyricfind.com`; questões de publishing são `publisher@lyricfind.com`. Isso prova que há uma rota comercial/de titular, não que o acesso de um consumidor autorize exportação de corpus, armazenamento local ou análise externa. [Partner Registration](https://www.lyricfind.com/publishing/partner-registration) · [FAQ de submissão e licenciamento](https://www.lyricfind.com/faq) · [Contact](https://www.lyricfind.com/contact)
- **Musixmatch:** a documentação oficial do SDK/API descreve uma base de letras licenciadas para uso em websites/aplicativos e requer registro/API key; orienta ler os termos próprios da API. O OpenAPI publicado aponta para `http://musixmatch.com/apiterms/` e lista `info@musixmatch.com` como contato. [SDK/API oficial](https://github.com/musixmatch/musixmatch-sdk) · [OpenAPI oficial](https://github.com/musixmatch/musixmatch-sdk/blob/master/swagger/swagger.json)
- **LRCLIB:** a documentação oficial oferece API aberta e retorna campos `plainLyrics`/`syncedLyrics`; exige identificação do cliente e respeito a limites/throttling. Ela também documenta denúncia de violação de copyright. Isso verifica disponibilidade técnica de consulta, não uma concessão de direitos de composição nem uma licença para criar cópia local ou fazer análise por IA. [API Docs](https://lrclib.net/docs) · [site do serviço](https://lrclib.net/)
- **Google Cloud / Vertex:** os termos atuais dizem que Google não usará Customer Data para treinar/fine-tunar modelos sem instrução/permissão prévia; em regra, prompts e outputs não são guardados fora da conta além do necessário para gerar o output, ausente instrução em contrário. A seção de Google Frontier Models prevê retenção de certos dados por até 30 dias na conta para revisão de segurança. Essas condições regulam o processamento por Google; não suprem a autorização que falta do titular/provedor da letra. [Service Specific Terms, §§18, 20(h), 34](https://cloud.google.com/terms/service-terms)

## Proibido ou sem autorização demonstrada

- **LyricFind:** os termos públicos encontrados são do site; não constituem concessão de licença de corpus. Nenhuma página pública consultada concede armazenamento integral ou encaminhamento das letras para Vertex.
- **Musixmatch:** o escopo público descrito é uso via API para lyrics em website/app. A página dos termos da API não abriu durante a checagem; armazenamento em massa, retenção local e envio para Vertex permanecem **não verificados**. Não interpretar “licensed lyrics” como autorização para qualquer finalidade.
- **LRCLIB:** a documentação não apresenta licença de conteúdo nem autorização de processamento externo; “API aberta” não resolve os direitos dos textos enviados por usuários. Não há nos materiais revistos uma rota formal de licenciamento de repertório. O repositório do software não é uma licença das composições/ letras.
- **Vertex:** a regra de não treinamento não é licença para obter nem transferir texto protegido. O contrato da fonte deve autorizar o envio ao processador/modelo específico e as condições de retenção aplicáveis.

## Próxima rota acionável

1. Solicitar a LyricFind, por `sales@lyricfind.com`, proposta/contrato de **data use** para até 70k+ letras. Se o requerente controlar direitos de parte do catálogo, usar a rota de titulares indicada por `publisher@lyricfind.com`/Partner Registration.
2. Para Musixmatch, completar o cadastro de desenvolvedor apenas depois de ler os termos da API e pedir por escrito a `info@musixmatch.com` um contrato/export empresarial que cubra o uso descrito abaixo. Não usar a API comum como base para ingestão em massa enquanto isso não estiver explícito.
3. Para LRCLIB, pedir esclarecimento de procedência/licenças ao projeto pelo [repositório oficial](https://github.com/tranxuanthang/lrclib); mesmo uma resposta do mantenedor sobre o banco não substitui autorização dos titulares das obras quando ele não tiver mandato para concedê-la.

O instrumento ou export precisa autorizar expressamente: (a) texto integral e armazenamento local; (b) envio/processamento por Google Cloud Vertex para classificação/análise, como processador, com modelo/região/retention definidos; (c) finalidade e produtos derivados permitidos; (d) território, prazo, exclusividade, retenção/apagamento e eventual sublicença a processadores; e (e) uma lista por obra/faixa com titular e prova de autoridade, idioma, identificador da gravação/edição (ISRC ou equivalente), versão, vigência/território e referência/hash do texto. Sem esse vínculo itemizado, a faixa continua fora do intake e do cálculo de readiness.

*Fontes web consultadas em 2026-12-01. A página de termos da API Musixmatch foi referenciada pela documentação oficial, mas não pôde ser aberta nesta checagem; nenhuma conclusão de permissão foi extraída dela. Este relatório registra evidência operacional, não substitui revisão jurídica do contrato obtido.*
