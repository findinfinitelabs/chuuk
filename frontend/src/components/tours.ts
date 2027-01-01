// The guide for each page a person uses: a few steps, each pointing at one
// part of the page (an element carrying data-tour="…") and saying what it is
// for. A step without a target is shown in the middle of the screen.

export interface TourStep {
  /** The data-tour name of the part of the page this step points at. */
  target?: string
  title: string
  body: string
}

export interface Tour {
  page: string
  steps: TourStep[]
}

const HELP: TourStep = {
  target: 'help',
  title: 'This guide is always here',
  body: 'Press How to use this page at any time to see the guide for the page you are on.',
}

export const TOURS: Record<string, Tour> = {
  '/': {
    page: 'Home',
    steps: [
      { title: 'Welcome', body: 'This site helps you read, study and speak Chuukese. Each page has a short guide like this one that points at the parts of the page and says what they do.' },
      { target: 'nav', title: 'The menu', body: 'Pages are grouped by what they are for. Analysis is for studying text, Learning for your own word list and flashcards, Ministry for preparing conversations and talks, and Search for looking something up or translating it.' },
      { target: 'home-start', title: 'Two quick ways in', body: 'Go straight to the translator, or look up a word or phrase in the dictionary.' },
      HELP,
    ],
  },
  '/lookup': {
    page: 'Word Lookup',
    steps: [
      { target: 'lookup-search', title: 'Type a word', body: 'Type a Chuukese word or an English one. Both are searched, and marks over letters do not have to be exact. Suggestions appear as you type.' },
      { target: 'lookup-actions', title: 'Search, and narrow it down', body: 'Press Search. Tick Exact match only when you want just that word and not the words that contain it. The filters beside it limit results by type or grammar.' },
      { title: 'What you get', body: 'Each result shows the word, its English, its definition and grammar, examples, and scripture references where the dictionary has them.' },
      HELP,
    ],
  },
  '/translate': {
    page: 'AI Translation',
    steps: [
      { target: 'translate-direction', title: 'Choose the direction', body: 'Chuukese to English, or English to Chuukese.' },
      { target: 'translate-input', title: 'Type what you want translated', body: 'Type or paste a word, phrase or sentence, then press Translate.' },
      { title: 'Two translations, side by side', body: 'Claude translates with the help of our dictionary, and Google Translate gives a second opinion. Below them is a phrase-by-phrase breakdown. If you know a better translation, type it under Your Correction and save it so it can be reviewed.' },
      HELP,
    ],
  },
  '/scripture': {
    page: 'Scripture Lookup',
    steps: [
      { target: 'scripture-citation', title: 'Type or paste a citation', body: 'Write it the way a publication does, in English or Chuukese: John 3:16, 17 or Än Salomon Afalafal 4:9-12. Several passages can be separated with a semicolon. Then press Look up.' },
      { target: 'scripture-books', title: 'Or pick a book', body: 'Books opens the list of Bible books. Choose a book and then a chapter to read it whole.' },
      { title: 'Reading the verses', body: 'Verses appear in Chuukese and English from the Bibles stored on this site. Hover a Chuukese word to see its meaning, and use the switches above the verses to change what is shown.' },
      HELP,
    ],
  },
  '/verb-lookup': {
    page: 'Verb Lookup',
    steps: [
      { target: 'verb-search', title: 'Type a verb', body: 'In Chuukese or English, for example álisi or help. Then press Look up.' },
      { target: 'verb-common', title: 'Or start from a common verb', body: 'These are the verbs used most in the stored sentences. Click one to open it.' },
      { title: 'What you get', body: 'The verb with every subject pronoun and tense marker, every object ending (me, you, him, us, them), and real example sentences. You can build a sentence of your own from any form.' },
      HELP,
    ],
  },
  '/sentences': {
    page: 'Sentence Analysis',
    steps: [
      { target: 'sentence-input', title: 'Paste a Chuukese sentence', body: 'Type or paste one sentence and press Analyze.' },
      { title: 'Reading the result', body: 'You see the sentence with a meaning on each word as you hover, a word-by-word line, a reading in plain English, and the published English when the sentence comes from wol.jw.org. Click a word to see examples, or to add or correct its dictionary entry.' },
      { target: 'history', title: 'Your earlier sentences', body: 'Sentences you analyzed are kept here. Click one to open it again without waiting.' },
      HELP,
    ],
  },
  '/article-analysis': {
    page: 'Article Analysis',
    steps: [
      { target: 'article-url', title: 'Give it an article', body: 'Paste the address of a Chuukese article from wol.jw.org and press Analyze. The matching English article is found for you, or you can paste its address too.' },
      { target: 'history', title: 'Saved articles', body: 'Every article that has been analyzed is kept here. Click one to open it straight away.' },
      { target: 'article-fold', title: 'Questions are folded', body: 'An article opens as a list of its study questions, each with a short summary of its paragraphs. Press a question to open it, or use Expand all.' },
      { title: 'Inside an open question', body: 'At the top is each paragraph in full with a meaning on every word as you hover, then its summary and the question. Below that is every sentence word by word, with a plain reading and the English from wol.jw.org. Click a word for examples or to suggest a dictionary entry.' },
      HELP,
    ],
  },
  '/game': {
    page: 'Translation Game',
    steps: [
      { target: 'game-header', title: 'Match English with Chuukese', body: 'The game shows the sentences of one article in both languages, and you pair each English sentence with the Chuukese that says the same thing.' },
      { target: 'game-rewards', title: 'Words that count', body: 'Each Chuukese word you link to its English in a confirmed match is counted here. Reach the number shown and a reward is sent to you.' },
      { target: 'game-url', title: 'Load an article', body: 'Paste the address of the English article from wol.jw.org and fetch it. The Chuukese article is found from it.' },
      { target: 'history', title: 'Carry on where you stopped', body: 'Articles you loaded before are listed here with the matches you already made.' },
      { title: 'Making a match', body: 'Click an English sentence, then the Chuukese sentence or sentences that say the same thing, and press Confirm Match. Each matched pair takes a colour, and inside a pair you can link single words to each other.' },
      HELP,
    ],
  },
  '/wol-search': {
    page: 'Watchtower Library',
    steps: [
      { target: 'wol-tabs', title: 'Two kinds of search', body: 'Sentence Search finds a word or phrase in real sentences. Verb Examples finds a verb with each of its subjects.' },
      { target: 'wol-search', title: 'Search for a word or phrase', body: 'Paste a word or phrase from a publication and press Search. Nothing is asked of wol.jw.org until you press the button, and a search someone already ran is reopened from the saved copy.' },
      { title: 'Meaning, and how the translators use it', body: 'Above the results you see what the word means from how it is used, beside what our dictionary says. How the translators use it lists the constructions it appears in, with alternatives you can use in a talk. The results then show a few scriptures and paragraphs in full, with links to the rest.' },
      { target: 'wol-learner', title: 'Keep and practise', body: 'My phrases holds the phrases you saved. Review cards due opens fill-in-the-blank practice on sentences you have studied.' },
      { target: 'history', title: 'Saved searches', body: 'Earlier searches are kept here and open without contacting wol.jw.org.' },
      HELP,
    ],
  },
  '/my-words': {
    page: 'My Words',
    steps: [
      { target: 'mywords-add', title: 'Add a word you want to learn', body: 'Type a word or phrase in English or Chuukese. As you type, words already in the dictionary appear underneath: pick one to add it as the dictionary has it. Or press Add and the other language is found, or translated when the dictionary does not have it. The microphone takes a spoken English word.' },
      { target: 'mywords-review', title: 'Review what is due', body: 'Each word is a flashcard with answers to pick from. The right answer turns green with its definition; a wrong pick turns red. A word you got right comes back after a longer wait each time; one you missed comes back tomorrow.' },
      { target: 'mywords-progress', title: 'Your progress', body: 'How many words you have, how many you have learned, how many are due, and how many days in a row you have added or reviewed something.' },
      { target: 'mywords-import', title: 'Bring in a list', body: 'Paste a list of pairs, such as a flashcard set you exported, to add many words at once.' },
      { target: 'mywords-list', title: 'Your list', body: 'Your words in alphabetical order, with how often each is used in the analysed articles, how well you know it and when it comes back. Press the English to open the dictionary entry under the row; press the number under Used to read the sentences the word is used in. Use the pencil to correct a word and the bin to remove it.' },
      HELP,
    ],
  },
  '/conversation': {
    page: 'Conversation Builder',
    steps: [
      { target: 'conversation-modes', title: 'Three ways to prepare', body: 'Guided steps walks you through a conversation from the meeting workbook. My own conversation lets you write one from scratch. Practice a visit lets you rehearse.' },
      { title: 'Follow the steps', body: 'In Guided steps, click a step on the diagram to see what to say in Chuukese, then click the answer the person gives to follow where the conversation goes. Your path lights up as you go.' },
      { title: 'Keep it', body: 'Turn English on or off with the switch at the top. Save keeps the conversation under My conversations, and Print gives you a copy to carry.' },
      HELP,
    ],
  },
  '/talks': {
    page: 'Talk Builder',
    steps: [
      { target: 'talk-new', title: 'Start from an outline', body: 'Press New talk from outline and paste or upload the outline. Its points and scriptures become the frame of your talk.' },
      { target: 'talk-list', title: 'Your talks', body: 'Talks you started are listed here. Click one to keep working on it.' },
      { title: 'Fill in each point', body: 'Under each point, add the Chuukese lines you want to say. You can type them, translate them, or send them here from Watchtower Library with Add to talk. Scriptures are filled in from the stored Bibles.' },
      { title: 'Deliver it', body: 'Print gives you a paper copy. Deliver opens a large-type view that you step through point by point from the platform.' },
      HELP,
    ],
  },
}

const SEEN = 'page-guide-seen:'

export function tourSeen(path: string): boolean {
  try {
    return window.localStorage.getItem(SEEN + path) === '1'
  } catch {
    return true // storage is closed to us: do not open the guide on every visit
  }
}

export function markTourSeen(path: string): void {
  try {
    window.localStorage.setItem(SEEN + path, '1')
  } catch {
    // nothing to remember it in
  }
}
