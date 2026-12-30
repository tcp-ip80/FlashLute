"""FlashLute: keeps Anki and Lute v3 in sync.

- New Lute terms become Anki notes, one deck per language.
- Answers given in Anki update the term status in Lute.
- Pages marked as read in Lute count as reviews of the terms they contain.
- Cards are rendered on the fly, with cloze example sentences taken from
  the texts read in Lute.

Copyright (C) 2026 tcp-ip_80@libero.it
Made with the contribution of Claude, Anthropic's AI model.
Licensed under the GNU Affero General Public License, version 3 or later:
see the LICENSE file. There is no warranty.
"""
from anki.cards import FSRSMemoryState
from anki.consts import (CARD_TYPE_REV, QUEUE_TYPE_NEW, QUEUE_TYPE_REV, QUEUE_TYPE_SUSPENDED,
                         STARTING_FACTOR)
from anki.errors import InvalidInput
from aqt import mw, gui_hooks
from aqt.utils import askUser, showInfo, showText, tooltip, qconnect
from aqt.qt import QAction, QApplication, QFileDialog, QProgressDialog, Qt
import datetime, html, json, os, pathlib, random, re, shlex, sqlite3, sys
from collections import defaultdict
from .corpusInterfaces import ExternalCorpora
from .luteInterface import LuteDb, ZWS, PARAGRAPH, renderSentence, sentenceSeparator

NOTETYPE = 'FlashLute'
STATUS_TO_ANKI_ANSWER = {1: 1, 2: 2, 3: 2, 4: 3, 5: 3, 99: 4}
ANKI_ANSWER_TO_STATUS = {1: 1, 2: 3, 3: 5, 4: 99}
# Answers given by FlashLute itself take 0 ms (see answerAutomatically): reviews
# below this threshold are not sent back to Lute, to avoid a Lute -> Anki -> Lute loop.
MIN_HUMAN_REVIEW_MS = 50
# First sync: well known words start as learned cards, with an interval chosen at
# random between these days, so that they don't all come back together. Anki calls
# "mature" the cards with an interval of at least 21 days.
WELL_KNOWN_FIRST_INTERVAL = (21, 90)
LUTE_DATE_FMT = '%Y-%m-%d %H:%M:%S'
CFG_LAST_LUTE_TO_ANKI = 'flashlute_lastLuteToAnkiReadDate'  # string, same format as TxReadDate
CFG_LAST_REVLOG_ID = 'flashlute_lastAnkiToLuteRevlogId'     # revlog id (ms)
# Anki writes the next interval above each answer button: the status change goes
# above the interval, and the whole bar gets the extra room it needs.
BOTTOM_BAR_STYLE = """
.stat, .stat2, #middle td[align=center] { padding-top: 30px !important; }
.flashlute-status { position: absolute; top: -22px; left: 50%;
    transform: translate(-50%, -100%); white-space: nowrap;
    font-size: small; font-weight: normal; }
"""
# Short names used by Lute for its special statuses
STATUS_LABELS = {0: '?', 98: 'Ign', 99: 'WK'}
# Lute's default status colours (--status-N-color in lute/static/css/styles.css)
STATUS_COLORS = {0: '#D5FFFF', 1: '#F5B8A9', 2: '#F5CCA9', 3: '#F5E1A9',
                 4: '#F5F3A9', 5: '#DDFFDD', 98: '#ee8577', 99: '#72da88'}
STATUS_BADGE_STYLE = ('color: #000; border-radius: 3px; padding: 0 4px; '
                      'box-shadow: inset 0 0 0 1px rgba(0, 0, 0, 0.2);')
# Placed before the CSS of the note type, so that users can override it there
STYLE = """.flashlute-cloze { color: blue; }
.nightMode .flashlute-cloze { color: lightblue; }
.flashlute-example { margin: 0.5em 0; }
"""
LUTE_INFO_PAGE = 'http://localhost:5001/version'  # 5001 is Lute's default port
FLATPAK_INFO = '/.flatpak-info'  # exists only inside Flatpak
LOG_DIR = os.path.join(os.path.dirname(__file__), 'user_files')  # kept across add-on updates


def nowLute():
    return datetime.datetime.now().strftime(LUTE_DATE_FMT)


def option(name, default):
    """Read from the configuration at every use: changes need no restart."""
    return (mw.addonManager.getConfig(__name__) or {}).get(name, default)


def writeLog(name, lines):
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        with open(os.path.join(LOG_DIR, name), 'w', encoding='utf-8') as f:
            f.write('\n'.join(lines))
    except OSError:
        pass


# ---------------------------------------------------------------- setup

def findNoteTypeId():
    """The id of the note type, None if it is missing: other profiles must
    not get it just because the add-on is installed."""
    model = mw.col.models.by_name(NOTETYPE)
    return None if model is None else model['id']


def setupNoteTemplates():
    """Create the note type if missing; always return its id (int)."""
    mm = mw.col.models
    model = mm.by_name(NOTETYPE)
    if model is None:
        model = mm.new(NOTETYPE)
        for name in ('luteId', 'language', 'text', 'extra'):
            mm.add_field(model, mm.new_field(name))
        template = mm.new_template('FlashLute')
        # What is seen where FlashLute can't show the examples, e.g. on a phone
        template['qfmt'] = ("{{luteId}}<br><br>FlashLute: study this card in Anki on the computer "
                            "where Lute is installed.")
        template['afmt'] = "{{FrontSide}}\n\n<hr id=answer>\n\n{{text}}"
        mm.add_template(model, template)
        model['sortf'] = 2  # Anki's Browser lists the words (text), not their numbers
        mm.add(model)
        model = mm.by_name(NOTETYPE)
    return model['id']


def findLutePathsFromInfoPage(url=LUTE_INFO_PAGE):
    from html.parser import HTMLParser
    import requests

    class InfoPageParser(HTMLParser):
        KEYS = {'Version', 'Data path', 'Database'}

        def __init__(self):
            super().__init__()
            self.stack, self.found = [], {}

        def handle_starttag(self, tag, attrs):
            self.stack.append(tag)

        def handle_endtag(self, tag):
            if tag in self.stack:
                del self.stack[len(self.stack) - 1 - self.stack[::-1].index(tag):]

        def handle_data(self, data):
            if self.stack and self.stack[-1] == 'p' and ':' in data:
                key, value = data.split(':', 1)
                if key.strip() in self.KEYS:
                    self.found[key.strip()] = value.strip()

    parser = InfoPageParser()
    with requests.Session() as session:
        session.trust_env = False  # no proxies: Lute is on this computer
        parser.feed(session.get(url, timeout=3).text)
    return parser.found


# Path given by Lute, if Anki can't see that file (Flatpak, Snap, Docker)
unreachablePath = None


def findLuteDbPath():
    global unreachablePath
    unreachablePath = None
    config = mw.addonManager.getConfig(__name__) or {}
    path = config.get('luteDbPath')
    if path and os.path.exists(path):
        return path
    try:
        found = findLutePathsFromInfoPage().get('Database')
    except Exception:  # Lute not running, page changed, etc.: discovery is best-effort
        found = None
    if found and os.path.exists(found):
        saveLuteDbPath(found)
        return found
    unreachablePath = found
    return None


def saveOption(name, value):
    config = mw.addonManager.getConfig(__name__) or {}
    config[name] = value
    mw.addonManager.writeConfig(__name__, config)


def saveLuteDbPath(path):
    saveOption('luteDbPath', path)


def isLuteDatabase(path):
    try:
        db = sqlite3.connect(pathlib.Path(path).absolute().as_uri() + '?mode=ro', uri=True, timeout=10)
        try:
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        finally:
            db.close()
    except sqlite3.Error:
        return False
    return {'words', 'sentences', 'texts', 'books', 'languages'} <= tables


def defaultLuteFolder():
    """Where Lute keeps its data unless told otherwise; the home folder if
    it is not there."""
    home = os.path.expanduser('~')
    if sys.platform == 'win32':
        folder = os.path.join(os.environ.get('LOCALAPPDATA', home), 'Lute3', 'Lute3')
    elif sys.platform == 'darwin':
        folder = os.path.join(home, 'Library', 'Application Support', 'Lute3')
    else:
        folder = os.path.join(os.environ.get('XDG_DATA_HOME') or os.path.join(home, '.local', 'share'), 'Lute3')
    return folder if os.path.isdir(folder) else home


def explainFlatpak():
    folder = (shlex.quote(os.path.dirname(unreachablePath)) if unreachablePath
              else '~/.local/share/Lute3')
    showText(
        "Anki was installed with Flatpak, which doesn't let it see Lute's database.\n\n"
        "To give Anki access to Lute's folder, close Anki and run this command in a terminal:\n\n"
        f"flatpak override --user --filesystem={folder} net.ankiweb.Anki\n\n"
        "Then open Anki and sync again. If Lute keeps its data in another folder, write that one: "
        "Lute shows it under About → Version and software info. If Lute runs in Docker, write the "
        "folder of your computer that contains lute.db.",
        title='FlashLute', copyBtn=True)


def isFlatpakTemporaryPath(path):
    """Flatpak's file dialog gives access to the chosen file alone. SQLite also
    needs to create its journal in the same folder, or the data are at risk."""
    return re.match(r'/run/(user/\d+|flatpak)/doc/', os.path.realpath(path)) is not None


def askLuteDbPath():
    """Let the user choose the database file. True if a valid one was chosen."""
    if unreachablePath and os.path.exists(FLATPAK_INFO):
        explainFlatpak()
        question = (
            "If Lute runs in Docker and you have already given Anki access to the folder of "
            "lute.db, choose the file now. Otherwise, answer No.\n\n"
            "Do you want to choose the file now?")
    elif unreachablePath:
        question = (
            f"Lute says that its database is here:\n\n{unreachablePath}\n\n"
            "but Anki can't see this file. There are two common reasons:\n\n"
            "• Lute runs in Docker, and this is a path inside Docker. Choose the file lute.db "
            "in the folder of your computer that you gave to Docker. On Windows and macOS this "
            "has not been tested: back up that file first, and close Lute while you use Anki.\n\n"
            "• Anki was installed as a Snap or in a similar way, and isn't allowed to see your "
            "files. Give it access to the folder above, or install Anki from apps.ankiweb.net.\n\n"
            "Do you want to choose the file now?")
    else:
        question = (
            "FlashLute could not find Lute's database.\n\n"
            f"It tried to read Lute's information page ({LUTE_INFO_PAGE}), which says where the "
            "database is, but without success. There are two common reasons:\n\n"
            "• Lute is not running. Answer No, start Lute, then choose Tools → Sync with Lute.\n\n"
            "• Lute is running on a port other than 5001. Choose the file yourself: it is usually "
            "called lute.db, and Lute shows where it is under About → Version and software info.\n\n"
            "Do you want to choose the file now?")
    if not askUser(question, title='FlashLute'):
        return False
    path = QFileDialog.getOpenFileName(
        mw, "Choose Lute's database", defaultLuteFolder(), "Lute database (*.db);;All files (*)")[0]
    if not path:
        return False
    if isFlatpakTemporaryPath(path):
        explainFlatpak()
        return False
    if not isLuteDatabase(path):
        showInfo("FlashLute: this file is not a Lute database.")
        return False
    saveLuteDbPath(os.path.normpath(path))
    return True


# ---------------------------------------------------------------- notes and decks

def notesByLuteId(noteModelId):
    """{WoID: Anki note id} for every FlashLute note."""
    result = {}
    for nid, flds in mw.col.db.all("SELECT id, flds FROM notes WHERE mid=?", noteModelId):
        try:
            result[int(flds.split('\x1f', 1)[0])] = nid
        except ValueError:
            pass
    return result


def findDecksByLanguage(noteModelId):
    """{LgID: deck id} inferred from existing cards (the highest card id wins).
    For cards in a filtered deck (e.g. custom study), their home deck."""
    decks = {}
    for flds, did in mw.col.db.all("""SELECT notes.flds,
            CASE WHEN cards.odid != 0 THEN cards.odid ELSE cards.did END FROM notes
            JOIN cards ON cards.nid = notes.id WHERE notes.mid=? ORDER BY cards.id""", noteModelId):
        try:
            decks[int(flds.split('\x1f')[1])] = int(did)
        except (ValueError, IndexError):
            pass
    return decks


def processEvents(progress):
    """Keep the progress dialog responsive. Before it is visible nothing stops
    the user from closing Anki or starting a review, so events have to wait."""
    if progress.isVisible():
        QApplication.processEvents()


def addNewWordsFromLute(luteDb, languageId, languageName, deckId, noteIdByWoId, progress):
    progress.setLabelText('New terms: ' + languageName)
    model = mw.col.models.by_name(NOTETYPE)
    # New cards are studied in this order: the least known words first
    words = luteDb.db.execute("""SELECT WoID, WoTextLC FROM words
        WHERE WoLgID=? AND WoStatus NOT IN (0, 98) ORDER BY WoStatus, WoID""", (languageId,)).fetchall()
    count = 0
    for n, (woId, woTextLc) in enumerate(words):
        if n % 50 == 0:
            progress.setValue(min(progress.value() + 50, progress.maximum()))
            processEvents(progress)
            if progress.wasCanceled():
                break
        if woId in noteIdByWoId:
            continue
        note = mw.col.new_note(model)
        note['luteId'] = str(woId)
        note['language'] = str(languageId)
        note['text'] = woTextLc
        mw.col.add_note(note, deckId)
        noteIdByWoId[woId] = note.id
        count += 1
    return count


# ---------------------------------------------------------------- status mapping

def calcNewWoStatus(oldWoStatus, ankiAnswer):
    if oldWoStatus == 98:
        return 98
    if oldWoStatus == 99:
        return 99 if ankiAnswer >= 3 else 5
    newWoStatus = ANKI_ANSWER_TO_STATUS[ankiAnswer]
    if oldWoStatus == 0:
        return newWoStatus
    newWoStatus = max(1, oldWoStatus - 2, newWoStatus)
    newWoStatus = min(oldWoStatus + 2, newWoStatus)
    return 99 if newWoStatus > 5 else newWoStatus


# Only the first answer of the day tells whether the word was remembered:
# repetitions of the same card on that day (learning steps) don't change the
# status in Lute. SQL condition on a revlog row; parameters: dayParams().
FIRST_ANSWER_OF_DAY = """NOT EXISTS (SELECT 1 FROM revlog AS earlier
    WHERE earlier.cid = revlog.cid AND earlier.id < revlog.id
    AND earlier.time > ? AND earlier.ease > 0
    AND (earlier.id / 1000 - ?) / 86400 = (revlog.id / 1000 - ?) / 86400)"""


def dayParams():
    """Days start at the hour set in Anki's preferences (4 a.m. by default)."""
    dayStart = mw.col.sched.day_cutoff % 86400
    return MIN_HUMAN_REVIEW_MS, dayStart, dayStart


def statusLabel(status):
    return STATUS_LABELS.get(status, str(status))


def statusBadge(status):
    """The status as a small label coloured like in Lute."""
    color = STATUS_COLORS.get(status, '#ddd')
    return (f'<span style="background-color: {color}; {STATUS_BADGE_STYLE}">'
            f'{statusLabel(status)}</span>')


def startAsLearned(noteIds):
    """Turn the new cards of these notes into review cards. Nothing is written
    in the review log, so today's limit of new cards is left for the other words."""
    today, fsrs = mw.col.sched.today, mw.col.get_config('fsrs', False)
    cards = []
    for nid in noteIds:
        card = mw.col.get_note(nid).cards()[0]
        if card.queue != QUEUE_TYPE_NEW:
            continue
        card.type, card.queue = CARD_TYPE_REV, QUEUE_TYPE_REV
        card.ivl = random.randint(*WELL_KNOWN_FIRST_INTERVAL)
        card.due = today + card.ivl
        card.factor = STARTING_FACTOR
        if fsrs:
            # stability is the interval; without it, Anki 24.11 starts again from scratch
            card.memory_state = FSRSMemoryState(stability=card.ivl, difficulty=5)
        cards.append(card)
    if cards:
        mw.col.update_cards(cards)
    return len(cards)


def answerAutomatically(card, answer):
    card.time_taken = lambda capped=True: 0  # tells this review from those of the user
    try:
        mw.col.sched.answerCard(card, answer)
    except InvalidInput:
        # After a study session Anki still has a queue of cards, and accepts
        # only the first of them. The refusal also discards the queue: the
        # second attempt works.
        mw.col.sched.answerCard(card, answer)


def updateWordFromLuteToAnki(nid, answer, statusChangedAt):
    """Answer the card if this is its first review, if the status was changed
    in Lute after the last review (statusChangedAt, Unix time) and implies a
    different answer, or if at least max(1 day, 1/3 of the interval) has passed."""
    card = mw.col.get_note(nid).cards()[0]
    if card.queue == QUEUE_TYPE_SUSPENDED:  # answering would unsuspend it
        return 'suspended'
    # ease 0: not a review, but e.g. a due date set by hand
    lastId, lastEase = mw.col.db.first(
        "SELECT max(id), ease FROM revlog WHERE cid=? AND ease>0", card.id)
    if lastId is not None:
        lastReviewDate = datetime.datetime.fromtimestamp(lastId / 1000)
        minIntervalDate = lastReviewDate + datetime.timedelta(days=max(1, card.ivl // 3))
        changedInLute = answer != lastEase and (statusChangedAt or 0) > lastId / 1000
        if not changedInLute and datetime.datetime.now() <= minIntervalDate:
            return 'skipped'
    answerAutomatically(card, answer)
    return 'UPDATED'


# ---------------------------------------------------------------- add-on

class LuteLiveUpdater:
    def __init__(self, luteDbPath):
        self.luteDb = LuteDb(luteDbPath)
        # {'review' or 'preview': (WoID, sentences)}: the answer side must show
        # the same sentences as the question side
        self.shownExamples = {}
        self.syncing = False
        self.externalCorpora = ExternalCorpora(self.luteDb.db, option('luteSourcePath', None))
        gui_hooks.card_will_show.append(self.onShowCard)
        gui_hooks.reviewer_will_end.append(self.updateFromAnkiToLute)
        gui_hooks.profile_will_close.append(self.onProfileWillClose)
        gui_hooks.reviewer_will_init_answer_buttons.append(self.onAnswerButtons)
        gui_hooks.reviewer_did_show_question.append(self.onShowQuestion)

    # ------------------------------------------------ Anki -> Lute

    def updateFromAnkiToLute(self, quiet=False):
        """Return False if Lute could not be updated."""
        noteModelId = findNoteTypeId()
        if noteModelId is None:
            return True
        lastRevlogId = mw.col.get_config(CFG_LAST_REVLOG_ID, 0)
        reviews = mw.col.db.all(f"""SELECT notes.flds, revlog.id, revlog.ease,
                {FIRST_ANSWER_OF_DAY} FROM revlog
            JOIN cards ON cards.id = revlog.cid
            JOIN notes ON notes.id = cards.nid
            WHERE notes.mid=? AND revlog.id>? AND revlog.time>? AND revlog.ease>0
            ORDER BY revlog.id""", *dayParams(), noteModelId, lastRevlogId, MIN_HUMAN_REVIEW_MS)
        if not reviews:
            return True
        log, updated, unchanged, repeated = [], 0, 0, 0
        try:
            for flds, revlogId, ease, isFirstOfDay in reviews:
                try:
                    woId = int(flds.split('\x1f', 1)[0])
                except ValueError:
                    continue
                if not isFirstOfDay:
                    repeated += 1
                    log.append(f'{woId} ease {ease}: already answered that day')
                    continue
                row = self.luteDb.db.execute(
                    "SELECT WoStatus FROM words WHERE WoID=?", (woId,)).fetchone()
                if row is None:
                    log.append(f'{woId}: no longer in Lute')
                    continue
                newStatus = calcNewWoStatus(row[0], ease)
                log.append(f'{woId} ease {ease}: {row[0]} -> {newStatus}')
                if newStatus == row[0]:
                    unchanged += 1
                    continue
                # WoStatusChanged is updated by a Lute trigger
                self.luteDb.db.execute(
                    "UPDATE words SET WoStatus=? WHERE WoID=?", (newStatus, woId))
                # ... which uses the current time. The status changed when the
                # card was answered: with the real time, a later sync can tell
                # this change from one made by the user in Lute.
                self.luteDb.db.execute(
                    "UPDATE words SET WoStatusChanged=datetime(?, 'unixepoch') WHERE WoID=?",
                    (revlogId // 1000, woId))
                updated += 1
            self.luteDb.db.commit()
        except sqlite3.Error as e:
            self.luteDb.db.rollback()
            showInfo(f"FlashLute: could not update Lute ({e}). Your reviews are safe "
                     "in Anki and will be sent to Lute next time.")
            return False
        except Exception:
            # never leave a transaction open: it would block Lute's writes
            self.luteDb.db.rollback()
            raise
        mw.col.set_config(CFG_LAST_REVLOG_ID, reviews[-1][1])
        writeLog('lastAnkiToLute.log', log)
        if not quiet:
            tooltip(f"FlashLute: {len(reviews)} reviews, {updated} terms updated in Lute, "
                    f"{unchanged} unchanged, {repeated} repeated on the same day")
        return True

    def onProfileWillClose(self):
        """reviewer_will_end is not called if Anki is closed during a review."""
        try:
            self.updateFromAnkiToLute(quiet=True)
        except Exception as e:  # never prevent Anki from closing: the next sync will try again
            print(f'FlashLute: could not update Lute: {e}')

    # ------------------------------------------------ answer buttons

    def effectiveStatus(self, woId, cardId):
        """(status, answered): the term's Lute status as it will be once the
        reviews of this session that have not reached Lute yet are applied
        (Lute is only updated when the reviewer closes), and whether the card
        was already answered today. (None, False) if the term is missing."""
        row = self.luteDb.db.execute(
            "SELECT WoStatus FROM words WHERE WoID=?", (woId,)).fetchone()
        if row is None:
            return None, False
        status = row[0]
        pending = mw.col.db.list(f"""SELECT ease FROM revlog
            WHERE cid=? AND id>? AND time>? AND ease>0 AND {FIRST_ANSWER_OF_DAY}
            ORDER BY id""", cardId, mw.col.get_config(CFG_LAST_REVLOG_ID, 0), MIN_HUMAN_REVIEW_MS,
            *dayParams())
        for ease in pending:
            status = calcNewWoStatus(status, ease)
        todayStart = (mw.col.sched.day_cutoff - 86400) * 1000
        answered = mw.col.db.scalar(
            "SELECT count() FROM revlog WHERE cid=? AND id>=? AND time>? AND ease>0",
            cardId, todayStart, MIN_HUMAN_REVIEW_MS) > 0
        return status, answered

    def onShowQuestion(self, card):
        """Make room above the answer buttons for the status changes. Done
        when the question appears, so that the bar doesn't move afterwards."""
        needed = card.note_type()['name'] == NOTETYPE and option('showLuteStatusOnButtons', True)
        web = mw.reviewer.bottom.web

        def onChanged(changed):
            if changed and not getattr(web, 'hidden', False):
                web.adjustHeightToFit()
        web.evalWithCallback(f"""(() => {{
            const old = document.getElementById('flashlute-style');
            if (!!old === {json.dumps(bool(needed))}) return false;
            if (old) {{ old.remove(); return true; }}
            const style = document.createElement('style');
            style.id = 'flashlute-style';
            style.textContent = {json.dumps(BOTTOM_BAR_STYLE)};
            document.head.appendChild(style);
            return true;
        }})()""", onChanged)

    def onAnswerButtons(self, buttons, reviewer, card):
        """Show above each button the Lute status change it would cause, e.g. 1→3."""
        if len(buttons) != 4 or not option('showLuteStatusOnButtons', True):
            return buttons
        try:
            if card.note_type()['name'] != NOTETYPE:
                return buttons
            status, answered = self.effectiveStatus(int(card.note()['luteId']), card.id)
        except (KeyError, ValueError, sqlite3.Error):
            return buttons
        if status is None:
            return buttons
        result = []
        for ease, label in buttons:
            newStatus = status if answered else calcNewWoStatus(status, ease)
            change = f'{statusBadge(status)}→{statusBadge(newStatus)}'
            result.append((ease, f'{label}<span class="flashlute-status">{change}</span>'))
        return tuple(result)

    # ------------------------------------------------ example sentences

    def findExampleSentences(self, woTextLc, languageId, nSentences=3, minTokens=15):
        ids = self.luteDb.findSentenceIds(
            woTextLc, languageId, option('spoilersAllowed', True))
        random.shuffle(ids)
        groups, used = [], set()
        for seId in ids[:nSentences * 5]:
            group = self.luteDb.getSentenceWithContext(seId, minTokens)
            texts = {seText for seText, _ in group}
            # two nearby sentences containing the term, each extended with
            # the other, would give the same example twice
            if not group or texts & used:
                continue
            used |= texts
            groups.append(group)
            if len(groups) == nSentences:
                break
        if len(groups) < nSentences:
            groups += [[sentence] for sentence in self.externalCorpora.findExampleSentences(
                languageId, woTextLc, nSentences - len(groups))]
        return groups

    @staticmethod
    def renderGroup(group, woTextLc, wrap):
        out, previous = '', ''
        for seText, seTextLc in group:
            plain = (seText or '').replace(ZWS, '').replace(PARAGRAPH, '')
            out += sentenceSeparator(previous, plain) + renderSentence(seText, seTextLc, woTextLc, wrap)
            previous = plain or previous
        return out.strip()

    def onShowCard(self, text, card, kind):
        if kind not in ('reviewQuestion', 'reviewAnswer', 'previewQuestion', 'previewAnswer'):
            return text
        if card.note_type()['name'] != NOTETYPE:
            return text
        style = f"<style>{STYLE}{card.note_type()['css']}</style>"
        try:
            woId = int(card.note()['luteId'])
            word = self.luteDb.db.execute("""SELECT WoText, WoTextLC, WoTranslation, WoLgID
                FROM words WHERE WoID=?""", (woId,)).fetchone()
            if word is None:
                savedText = html.escape(card.note()['text'].replace(ZWS, ''))
                return f"{style}{savedText}<br><br>FlashLute: this word is no longer in Lute"
            woText, woTextLc, translation, languageId = word
            context = 'review' if kind.startswith('review') else 'preview'
            # new sentences every time the question is shown
            if kind.endswith('Question') or self.shownExamples.get(context, (None,))[0] != woId:
                self.shownExamples[context] = (woId, self.findExampleSentences(woTextLc, languageId))
        except (KeyError, ValueError, sqlite3.Error) as e:
            # an exception here would make Anki drop the hook until restart
            return f"{text}<br>FlashLute: {html.escape(str(e))}"
        groups = self.shownExamples[context][1]

        if kind.endswith('Question'):
            wrap = lambda t: '<span class="flashlute-cloze">[...]</span>'
            answer = ''
        else:
            wrap = lambda t: f'<span class="flashlute-cloze">{t}</span>'
            answer = f'<hr id=answer>{html.escape(woText.replace(ZWS, ""))}'
        examples = [self.renderGroup(g, woTextLc, wrap) for g in groups]
        translation = html.escape(translation or '').replace('\n', '<br>')
        # dir=auto: right-to-left languages get the right direction
        examplesHtml = ''.join(f'<div class="flashlute-example" dir="auto">{e}</div>'
                               for e in examples) or '<i>no examples</i>'
        return f"{style}{translation}<br>examples:<br>{examplesHtml}{answer}"

    # ------------------------------------------------ Lute -> Anki

    def loadTerms(self, languageId):
        """{WoTextLC (with its U+200B separators): (WoID, WoStatus, Unix time
        of the last status change)}"""
        return {lc: (woId, status, changedAt) for woId, lc, status, changedAt in self.luteDb.db.execute(
            """SELECT WoID, WoTextLC, WoStatus, CAST(strftime('%s', WoStatusChanged) AS INTEGER)
               FROM words WHERE WoLgID=?""", (languageId,))}

    def updateFromLuteToAnki(self, progress, noteIdByWoId, languageNames):
        since = mw.col.get_config(CFG_LAST_LUTE_TO_ANKI, None)
        startedAt = nowLute()  # taken before the query: pages read during the sync are not lost
        if since is None:
            # First sync: pages read in the past don't count as reviews. Otherwise
            # hundreds of cards would have to be studied on the first day, because
            # Anki's daily limits don't apply to cards that are already in learning.
            wellKnown = [woId for woId, in self.luteDb.db.execute(
                "SELECT WoID FROM words WHERE WoStatus=99").fetchall()]
            learned = startAsLearned([noteIdByWoId[w] for w in wellKnown if w in noteIdByWoId])
            mw.col.set_config(CFG_LAST_LUTE_TO_ANKI, startedAt)
            return {'UPDATED': learned}
        sentencesByLanguage = defaultdict(list)
        for languageId, seTextLc in self.luteDb.readSentencesSince(since):
            sentencesByLanguage[languageId].append(seTextLc)

        toUpdate = []  # (languageId, WoTextLC, WoID, WoStatus, statusChangedAt)
        for languageId, sentences in sentencesByLanguage.items():
            progress.setLabelText('Reading texts: ' + languageNames.get(languageId, str(languageId)))
            processEvents(progress)
            terms = self.loadTerms(languageId)
            multiByFirstToken = defaultdict(list)
            for k in terms:
                if ZWS in k:
                    multiByFirstToken[k.split(ZWS, 1)[0]].append(k)
            found = set()
            for seLc in sentences:
                for t in set(seLc.split(ZWS)):
                    if t in terms:
                        found.add(t)
                    for k in multiByFirstToken.get(t, ()):
                        if ZWS + k + ZWS in seLc:
                            found.add(k)
            toUpdate += [(languageId, k) + terms[k] for k in found]

        progress.setMaximum(max(1, progress.value() + len(toUpdate)))
        log, counts = [], defaultdict(int)
        for languageId, woTextLc, woId, status, changedAt in toUpdate:
            if progress.wasCanceled():
                return counts  # timestamp not advanced: the next sync picks up from here
            progress.setValue(progress.value() + 1)
            processEvents(progress)
            name = f"{languageNames.get(languageId, languageId)}\t{woTextLc.replace(ZWS, '')}"
            if status in (0, 98):
                result = 'ignored'
            elif woId not in noteIdByWoId:
                result = 'missing'
            else:
                try:
                    result = updateWordFromLuteToAnki(
                        noteIdByWoId[woId], STATUS_TO_ANKI_ANSWER[status], changedAt)
                except Exception as e:  # one faulty card must not stop the sync
                    result = f'ERROR {e}'
            counts[result.split()[0]] += 1
            log.append(f'{result}\t{name}')
        mw.col.set_config(CFG_LAST_LUTE_TO_ANKI, startedAt)
        writeLog('lastLuteToAnki.log', log)
        return counts

    # ------------------------------------------------ synchronization

    def confirmFirstSync(self, quiet=False):
        """Before creating the first cards, tell the user what will happen.
        quiet: say nothing if there are no words yet."""
        if notesByLuteId(findNoteTypeId()):
            return True
        nWords = self.luteDb.db.execute(
            "SELECT count(*) FROM words WHERE WoStatus NOT IN (0, 98)").fetchone()[0]
        if nWords == 0:
            if not quiet:
                showInfo("FlashLute found Lute, but you have not saved any words there yet. Save some "
                         "while you read: the next time you start Anki, FlashLute will offer to "
                         "turn them into cards.")
            return False
        saveOption('firstSyncOffered', True)
        return askUser(
            f"This is your first sync with Lute. FlashLute will create {nWords} cards, "
            "one for each word you have saved in Lute, in one deck per language. Well Known words "
            "start as already learned; Anki will introduce the others a few at a time (you can "
            "change how many each day in the deck options).\n\n"
            "From now on, your answers in Anki will change the status of the words in Lute: "
            "please back up your Lute database first.\n\n"
            "Do you want to continue? If you answer No, you can do it later: choose "
            "Tools → Sync with Lute.", title='FlashLute')

    def syncLute(self, automatic=False):
        """An automatic sync (at startup) says nothing if there was nothing new."""
        if self.syncing:  # two syncs at the same time would create every new card twice
            return
        self.syncing = True
        try:
            self.runSync(automatic)
        finally:
            self.syncing = False

    def runSync(self, automatic):
        progress = None
        # First send to Lute any reviews not yet processed (e.g. the sync was
        # started while the reviewer was open, or the last update failed
        # because Lute's database was locked), so that the Lute -> Anki step
        # works on up-to-date statuses.
        if not self.updateFromAnkiToLute(quiet=True):
            return  # statuses in Lute are out of date: they would give wrong answers
        try:
            noteModelId = setupNoteTemplates()
            decks = findDecksByLanguage(noteModelId)
            noteIdByWoId = notesByLuteId(noteModelId)
            if not noteIdByWoId:  # first sync, or first after the user has deleted all the cards
                mw.col.remove_config(CFG_LAST_LUTE_TO_ANKI)
            languages = self.luteDb.loadLanguagesInfo()
            wordCount = self.luteDb.db.execute(
                "SELECT count(*) FROM words WHERE WoStatus NOT IN (0, 98)").fetchone()[0]
            progress = QProgressDialog('FlashLute', 'Cancel', 0, max(1, wordCount), mw)
            progress.setWindowModality(Qt.WindowModality.WindowModal)
            # at startup, show the dialog only if the sync takes a while
            progress.setMinimumDuration(1000 if automatic else 0)
            # otherwise the dialog closes and resets itself when the
            # first step reaches its maximum
            progress.setAutoReset(False)
            progress.setAutoClose(False)
            progress.setValue(0)

            added, languageNames = {}, {}
            for languageId, languageName in languages:
                languageNames[languageId] = languageName
                if languageId not in decks:
                    decks[languageId] = mw.col.decks.add_normal_deck_with_name(
                        'FlashLute::' + languageName).id
                added[languageName] = addNewWordsFromLute(
                    self.luteDb, languageId, languageName, decks[languageId], noteIdByWoId, progress)
                if progress.wasCanceled():
                    break
            counts = {}
            if not progress.wasCanceled():
                counts = self.updateFromLuteToAnki(progress, noteIdByWoId, languageNames)
        except sqlite3.OperationalError as e:
            showInfo(f"FlashLute: Lute database error ({e}). "
                     "If Lute is busy writing, please try again in a moment.")
            return
        finally:
            if progress is not None:
                progress.close()
                progress.deleteLater()
        mw.reset()
        if automatic and not (any(added.values()) or counts.get('UPDATED') or counts.get('ERROR')):
            return
        newNotes = ', '.join(f'{k}: {v}' for k, v in added.items() if v) or 'none'
        showInfo(f"""New notes: {newNotes}
Updated from Lute: {counts.get('UPDATED', 0)}
Errors: {counts.get('ERROR', 0)}
Not updated (too early): {counts.get('skipped', 0)}
Ignored, suspended or without a card: {counts.get('ignored', 0) + counts.get('suspended', 0) + counts.get('missing', 0)}""")


luteLiveUpdater = None
menuAction = None


def connectToLute():
    """Return the updater, connecting to Lute's database if necessary;
    None if the database cannot be found."""
    global luteLiveUpdater
    if luteLiveUpdater is None:
        luteDbPath = findLuteDbPath()
        if luteDbPath is None:
            return None
        luteLiveUpdater = LuteLiveUpdater(luteDbPath)
    return luteLiveUpdater


def explainNotWritable(error):
    if 'locked' in str(error):
        showInfo("FlashLute: Lute is busy writing. Please try again in a moment.")
        return
    showInfo("FlashLute can read Lute's database but can't change it, so your answers could not "
             f"reach Lute. The sync was not done.\n\n{option('luteDbPath', '')}\n({error})\n\n"
             "Make sure that you are allowed to change both this file and its folder, then restart "
             "Anki and sync again. If Lute runs in Docker, they may belong to the administrator.")


def onSyncAction(checked=False, quiet=False):
    try:
        updater = connectToLute()
        if updater is None and askLuteDbPath():
            updater = connectToLute()
        if updater is None:
            return
        if not updater.luteDb.isSupported():
            showInfo("FlashLute needs Lute 3.7.0 or later. Please update Lute, start it "
                     "and sync again.")
            return
        try:
            updater.luteDb.checkWritable()
        except sqlite3.OperationalError as e:
            explainNotWritable(e)
            return
        if not updater.confirmFirstSync(quiet):
            return
    except sqlite3.Error as e:
        showInfo(f"FlashLute: could not open the Lute database ({e}).")
        return
    updater.syncLute()


def scheduleSyncAtStartup():
    if not option('syncAtStartup', True):
        return
    updater = luteLiveUpdater
    hasCards = bool(notesByLuteId(findNoteTypeId()))
    if updater is None or not (hasCards or option('firstSyncOffered', False)):
        # First sync: the user has to confirm it. It is offered only once, so that
        # deleted cards don't come back and the other profiles are left alone.
        def syncAtStartup():
            if mw.col is not None and luteLiveUpdater is updater:  # not started from the menu
                onSyncAction(quiet=updater is not None)
    elif hasCards and mw.col.get_config(CFG_LAST_LUTE_TO_ANKI, None) is not None:
        def syncAtStartup():
            if mw.col is not None:
                updater.syncLute(automatic=True)
    else:
        return
    # single_shot waits until no other operation is in progress
    runSoon = lambda: mw.progress.single_shot(100, syncAtStartup)
    if not mw.can_auto_sync():
        runSoon()
        return

    # Anki is about to sync with AnkiWeb: wait for it to finish
    def afterAnkiWebSync():
        # removed later: changing the list of hooks while Anki goes through
        # it would skip the hook of another add-on
        mw.progress.single_shot(0, lambda: gui_hooks.sync_did_finish.remove(afterAnkiWebSync), False)
        runSoon()
    gui_hooks.sync_did_finish.append(afterAnkiWebSync)


def initFlashLute():
    global menuAction
    if menuAction is None:
        menuAction = QAction("Sync with Lute", mw)
        mw.form.menuTools.addAction(menuAction)
        qconnect(menuAction.triggered, onSyncAction)
    path = option('luteDbPath', '')
    if path:
        # If the file has disappeared, looking for it again is left to the user:
        # when Lute is closed, on Windows it blocks Anki for a few seconds
        if not os.path.exists(path):
            return
        try:
            connectToLute()
        except sqlite3.Error:
            return  # reported when the user starts a sync
    scheduleSyncAtStartup()


gui_hooks.profile_did_open.append(initFlashLute)
