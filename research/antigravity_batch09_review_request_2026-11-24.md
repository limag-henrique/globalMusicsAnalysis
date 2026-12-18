# Antigravity review request — batch 09

Status: prepared, not sent. The Antigravity window opened, but `sky.activate_window` failed twice after refreshing the window list. No prompt or lyric text was transmitted.

Sending this request would let Antigravity read the 20 complete lyric texts in the frozen local packet below. The exact packet and manifest hashes are included so the review can fail closed if the files change.

## Prepared message

Faça uma revisão independente, somente leitura, do lote de letras congelado em `data/runtime/offline-lyrics-replay-20261124-09/frozen-mixed-script-review-20-distinct/review-packet.json`. Antes de avaliar, confirme que o pacote tem SHA-256 `e5e09b245a808833419897b43ec8d23b070406420a0bcf353d5cc34f06dfc728`, que `manifest.json` tem SHA-256 `fb4f1a5f4ebec5d24617e62d72f6c07ad812e34c03931ed9d3a062b83883d146` e que os 20 hashes individuais correspondem ao manifesto. Se qualquer verificação falhar, interrompa.

Examine apenas defeitos visíveis de importação em cada texto: caracteres de outro alfabeto embutidos em palavras, truncamento, artefatos HTML, repetição ou fragmentos suspeitos. Não consulte a internet, não use letras de memória, não corrija nem reescreva os originais e não leia os pareceres de outros revisores. Para cada `song_id`, devolva `clear`, `manual` ou `reject`, um código de motivo e uma justificativa curta sem citar trechos da letra. `reject` exige defeito visível inequívoco; encaminhe ambiguidades a `manual`.

Guarde o recibo somente em `data/runtime/offline-lyrics-replay-20261124-09/antigravity-review/review.json`, usando o schema `lyrics-independent-review-v1` e preservando IDs e hashes de texto. Esse parecer avalia somente a qualidade textual de importação: não certifica a letra contra áudio/gravação/edição, direitos, aprovação científica nem elegibilidade para Vertex. Não promova nenhuma letra.
