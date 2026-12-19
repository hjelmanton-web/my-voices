# My Voices

En mobil webbapp: spela in en röst och låt den säga vad du vill, på många språk. Spara flera röster och dina senaste klipp.

**Röstmotorer**
- **Gratis (standard):** [Chatterbox Multilingual](https://github.com/resemble-ai/chatterbox) (öppen källkod, MIT) via Resemble AI:s gratis Hugging Face-sida. 23 språk, bland annat svenska. Rösterna sparas på mobilen. Sidan har kö och en daglig gratiskvot; en gratis Hugging Face-token ger mer.
- **ElevenLabs:** bäst kvalitet, men röstkloning kräver betald plan.

Nycklar sparas bara i mobilens webbläsare och skickas bara till respektive tjänst. De finns aldrig i det här repot.

Kopiera bara din egen röst, eller en röst du har fått lov att kopiera.

`gradio-client.js` är webbläsarversionen av [@gradio/client](https://www.npmjs.com/package/@gradio/client) 2.9.0 (Apache-2.0, se `gradio-client.LICENSE`).

**Installera:** öppna länken i Chrome på Android → ⋮ → *Installera app*. På iPhone: Safari → Dela → *Lägg till på hemskärmen*.
