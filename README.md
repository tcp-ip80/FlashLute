# FlashLute

Two-way sync between Lute and Anki, with ever-changing example sentences.

**Install it from [AnkiWeb](https://ankiweb.net/shared/info/903025565)**: the code is `903025565`.

I created this add-on to combine [Lute](https://github.com/LuteOrg/lute-v3) and Anki, two excellent free-software tools for learning languages, and to improve on the **Massive-Context Cloze Deletion** (MCCD) study technique. As you use Lute and Anki, each updates the data in the other.

If you know [LUTE to Anki importer](https://ankiweb.net/shared/info/731717372), the two add-ons have different aims. That one copies your terms from Lute into simple cards with the term and its translation, a good choice if you want cards that you can also study on your phone. FlashLute works in both directions: what you read in Lute counts in Anki, your answers in Anki change the status of the words in Lute, and the cards show sentences from your own texts, different at every review.

## What it does

- **Cards are created from Lute.** Every word you save in Lute while reading becomes a cloze deletion card, in one deck per language, so there are no cards to write by hand. At the first sync, *Well Known* words start as already learned; the others start as new cards.
- **A new context at every review.** Each card displays the translation you wrote in Lute and up to three sentences in which the word is hidden. The sentences are picked at random from the pages you have opened in Lute. Short sentences come with their neighbours, so there is enough context to work the word out. This addresses one of the greatest limits of MCCD, always seeing the same sentence, and you no longer need to find the perfect one.
- **Reading in Lute counts as reviewing.** When you mark a page as read, the cards of its words count as reviewed in Anki at the next sync (with some exceptions, see below). This spares you the dullest part of a vocabulary deck, drilling very common words that you already meet on every page, and lets you focus on the words you haven't come across in your recent reading.
- **Anki reviews are reflected in Lute.** Your answers change the status of the word in Lute. For example, if a word has status 5 and you answer *Easy* in Anki, it becomes *Well Known*. Above each answer button you can see the change it will cause.

## A few choices worth knowing

- Meeting a word ten times in a day doesn't make ten reviews. A page you have read counts as a review only if the card has never been reviewed, if you have changed the word's status in Lute since the last review, or if enough time has passed: at least one day, and at least a third of the card's current interval. Anki stores every review in its database, which is synced over the internet: this keeps thousands of reviews of very common words from bloating it.
- Only your first answer of the day to each card changes the status in Lute, by at most two levels. *Ignored* words are never touched, and a *Well Known* word goes back to level 5 only if you answer *Again* or *Hard*.
- Expressions of several words work too.
- A default deck is created for each language. You can rename the decks or move the cards: FlashLute will still recognize them, and will put new cards in the deck that contains the most recent card in the same language.
- If you don't want to study a word, suspend its card. If you delete it, it comes back at the next sync.
- FlashLute recognizes its cards by their note type, called "FlashLute". It assumes that all the notes of this type have its format, and that it can create, edit and delete them at will. If you already have a note type with this name, rename it before installing FlashLute.
- Examples can also come from pages you have opened but not yet marked as read. To avoid spoilers, set `spoilersAllowed` to `false` in *Tools → Add-ons → FlashLute → Config*.

## Limitations

- Cards are built on the spot from your Lute library, so you can study them only in **Anki on the computer where Lute is installed**, not on AnkiDroid, AnkiMobile or AnkiWeb.
- The cards are tied to one Lute database: don't switch to a different one while keeping the old cards.
- Requires **Anki 23.10 or later** and **Lute 3.7.0 or later** (tested on Linux with Anki 23.10, 24.11, 25.09 and 26.11, and with Lute 3.7.0 and 3.10.3).

## Getting started

1. Back up your Lute database: FlashLute changes the status of your words in it.
2. In Anki, choose *Tools → Add-ons → Get Add-ons* and enter the code `903025565`. Then start Lute and restart Anki. You can also install the file from the [Releases page](https://github.com/tcp-ip80/FlashLute/releases/latest) with *Install from file*, but then you don't get automatic updates. Don't keep both copies: Anki would run them together.
3. FlashLute finds Lute's database by itself, tells you how many cards it is about to create and, if you agree, turns your words into cards in the decks *FlashLute::(language)*. If you prefer to do this later, choose *Tools → Sync with Lute* when you are ready.
4. Study those decks as usual. Your answers are sent to Lute when you leave the review screen or close Anki.
5. Read in Lute and mark the pages as read: from now on, they count as reviews. FlashLute syncs every time Anki starts, even if Lute is closed; to sync while Anki is open, choose *Tools → Sync with Lute*.

## For advanced users: more example sentences

FlashLute can also take sentences from external corpora, such as those distributed with [NLTK](https://www.nltk.org), when Lute has fewer than three examples of a word. In this first release the feature is inactive until you set it up:

1. Select FlashLute in *Tools → Add-ons*, click *View Files* and open a terminal in the `user_files` folder (create it if it is missing).
2. Install NLTK there, using the same version of Python as Anki (for example 3.13: see *Help → About*):
   `python -m pip install --target pythonPackages nltk`
3. Go to the new `pythonPackages` folder and download some corpora:
   `python -m nltk.downloader europarl_raw gutenberg`
4. On Linux and macOS, make sure that only you can change them, or NLTK may refuse to read them:
   `chmod -R go-w ~/nltk_data`
5. Restart Anki. These sentences end with the name of their corpus, for example *(europarl)*. If you don't see any, `user_files/corpora.log` tells you why.

NLTK has texts in English, French, German, Spanish, Italian, Portuguese, Dutch, Danish, Swedish, Finnish and Greek. If you can program in Python, you can also add a corpus of your own: [`corpusInterfaces/__init__.py`](corpusInterfaces/__init__.py) explains how.

## Bugs and suggestions

For questions and help, write in the [support thread on the Anki forum](https://forums.ankiweb.net/t/flashlute-two-way-sync-with-lute-support-thread/75374). For bugs and proposals about the code, you can also open an [issue](https://github.com/tcp-ip80/FlashLute/issues). My e-mail address is tcp-ip_80@libero.it. It helps to know your operating system and the versions of Anki and Lute (in Lute: *About → Version and software info*). FlashLute has only been used on Linux so far, so reports from Windows and macOS are especially welcome.

## For developers

| File | Content |
|---|---|
| [`__init__.py`](__init__.py) | the sync in both directions, the cards, the answer buttons, the menu |
| [`luteInterface.py`](luteInterface.py) | the queries on Lute's database |
| [`corpusInterfaces/`](corpusInterfaces) | the optional external corpora, separate from the rest |
| [`config.md`](config.md) | the options, as shown in Anki |

Some things that are useful to know before changing the code:

- Lute stores its sentences already split into tokens, separated by U+200B. FlashLute reads them from the database, so it doesn't need Lute's parsers and works with every language.
- In Lute's database, FlashLute changes only `WoStatus` and `WoStatusChanged` in the table `words`.
- Automatic reviews are recorded in Anki with a duration of 0 ms. This tells them apart from your answers, so they are not sent back to Lute.
- An exception in the hook `card_will_show` makes Anki disable it until the next start, so errors have to be handled inside it.

To try your changes, copy or link this folder into Anki's `addons21` folder and restart Anki. Work on a copy of your Lute database and in a separate Anki profile.

To build the package, commit your changes and run:

```
git archive --format=zip --output=FlashLute.ankiaddon HEAD
```

`.gitattributes` leaves out the files that Anki doesn't need.

## License

Copyright (C) 2026 tcp-ip_80@libero.it. Made with the contribution of Claude, Anthropic's AI model.

FlashLute is free software, released under the [GNU Affero General Public License](LICENSE), version 3 or later. There is no warranty.
