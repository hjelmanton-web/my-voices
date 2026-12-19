# Vinnarchans

En mobil webbapp som räknar ut vinnarchansen i spel. Fota tärningarna (appen räknar prickarna) eller korten, eller tryck in dem.

- **Tärningar (Yatzy):** chans att få Yatzy, fyrtal, kåk, triss, stegar och två par, och vilka tärningar du ska spara.
- **Poker (Texas Hold'em):** chans att vinna mot 1–8 motståndare (simulering), och vilken hand du troligen får.
- **Blackjack:** bästa drag (stanna, ta kort, dubbla) med vinstchans för varje.
- **Fota kort (beta):** `cards.onnx` är modellen [playing-cards-yolov8](https://huggingface.co/mustafakemal0146/playing-cards-yolov8) (MIT) omgjord till ONNX och körs i mobilen med onnxruntime-web. Den gissar ofta fel – kolla alltid korten.

Allt räknas i mobilen, inga bilder skickas någonstans.

**Installera:** öppna länken i Chrome på Android → ⋮ → *Installera app*. På iPhone: Safari → Dela → *Lägg till på hemskärmen*.

(Tidigare låg appen My Voices här. Den finns kvar i git-historiken.)
