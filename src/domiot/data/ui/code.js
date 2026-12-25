// The studio's code editor: CodeMirror (codemirror.js) with the studio's colours, its
// words in French, Arduino's functions, and the errors on their lines. One editor shows
// one file at a time; each file keeps its own cursor and undo history.
"use strict";

// Arduino's functions: [name, what to insert (${} are the places to fill), what it does]
const ARDUINO = [
  ["pinMode", "pinMode(${broche}, ${OUTPUT});", T("Dit si une broche est une entrée (INPUT, INPUT_PULLUP, INPUT_PULLDOWN) ou une sortie (OUTPUT).")],
  ["digitalWrite", "digitalWrite(${broche}, ${HIGH});", T("Met une sortie à HIGH (3,3 V, 5 V sur un Arduino) ou à LOW (0 V).")],
  ["digitalRead", "digitalRead(${broche})", T("Lit une entrée : HIGH ou LOW.")],
  ["analogRead", "analogRead(${broche})", T("Lit une tension sur une broche analogique : de 0 à 4095 sur un ESP32, à 1023 sur un Arduino ou un Pico.")],
  ["analogReadMilliVolts", "analogReadMilliVolts(${broche})", T("Lit une tension sur une broche analogique, en millivolts.")],
  ["analogWrite", "analogWrite(${broche}, ${128});", T("Règle la puissance d'une sortie (PWM) : de 0 à 255.")],
  ["ledcAttach", "ledcAttach(${broche}, ${5000}, ${8});", T("Prépare une sortie PWM : fréquence en Hz, puis nombre de bits.")],
  ["ledcWrite", "ledcWrite(${broche}, ${128});", T("Règle une sortie PWM préparée par ledcAttach.")],
  ["delay", "delay(${1000});", T("Attend, en millisecondes. Rien d'autre n'avance dans loop() pendant ce temps.")],
  ["delayMicroseconds", "delayMicroseconds(${10});", T("Attend, en microsecondes.")],
  ["millis", "millis()", T("Le temps depuis le démarrage, en millisecondes.")],
  ["micros", "micros()", T("Le temps depuis le démarrage, en microsecondes.")],
  ["map", "map(${valeur}, ${0}, ${4095}, ${0}, ${100})", T("Ramène une valeur d'une plage à une autre.")],
  ["constrain", "constrain(${valeur}, ${0}, ${100})", T("Garde une valeur entre un minimum et un maximum.")],
  ["random", "random(${0}, ${100})", T("Un nombre au hasard ; le maximum n'est jamais atteint.")],
  ["tone", "tone(${broche}, ${440});", T("Joue une note sur un buzzer passif, en Hz.")],
  ["noTone", "noTone(${broche});", T("Arrête la note.")],
  ["pulseIn", "pulseIn(${broche}, ${HIGH})", T("Mesure la durée d'une impulsion, en microsecondes.")],
  ["attachInterrupt", "attachInterrupt(digitalPinToInterrupt(${broche}), ${fonction}, ${FALLING});", T("Appelle une fonction dès que la broche change (RISING, FALLING ou CHANGE).")],
  ["Serial.begin", "Serial.begin(${115200});", T("Ouvre le moniteur série.")],
  ["Serial.println", "Serial.println(${\"texte\"});", T("Écrit une ligne dans le moniteur série.")],
  ["Serial.print", "Serial.print(${\"texte\"});", T("Écrit dans le moniteur série, sans aller à la ligne.")],
  ["Serial.printf", "Serial.printf(\"${valeur = %d}\\n\", ${valeur});", T("Écrit une ligne avec des valeurs : %d un entier, %.1f un nombre à virgule, %s un texte.")],
  ["Wire.begin", "Wire.begin(${SDA}, ${SCL});", T("Démarre le bus I2C sur deux broches.")],
  ["WiFi.begin", "WiFi.begin(${ssid}, ${motDePasse});", T("Se connecte au Wi-Fi (#include <WiFi.h>). Dans le simulateur : \"Espressif\", sans mot de passe.")],
  ["esp_deep_sleep_start", "esp_deep_sleep_start();", T("Met la puce en veille profonde. Au réveil, le programme repart de setup().")],
  ["esp_sleep_enable_timer_wakeup", "esp_sleep_enable_timer_wakeup(${60} * 1000000ULL);", T("Réveillera la puce après ce temps, en microsecondes.")],
];
const ARDUINO_WORDS = ["HIGH", "LOW", "INPUT", "OUTPUT", "INPUT_PULLUP", "INPUT_PULLDOWN", "RISING", "FALLING", "CHANGE", "LED_BUILTIN", "setup", "loop", "String", "uint8_t", "uint16_t", "uint32_t"];

const PHRASES = LANG !== "fr" ? {} : {
  "Find": "Chercher", "Replace": "Remplacer par", "next": "suivant", "previous": "précédent", "all": "tout",
  "match case": "majuscules", "by word": "mot entier", "regexp": "regexp", "replace": "remplacer",
  "replace all": "tout remplacer", "close": "fermer", "current match": "résultat courant",
  "replaced $ matches": "$ remplacements", "replaced match on line $": "remplacé ligne $", "on line": "à la ligne",
  "Go to line": "Aller à la ligne", "go": "aller", "Diagnostics": "Problèmes", "No diagnostics": "Aucun problème",
  "Folded lines": "Lignes repliées", "Unfolded lines": "Lignes dépliées", "to": "à", "folded code": "code replié",
  "unfold": "déplier", "Fold line": "Replier", "Unfold line": "Déplier", "Completions": "Propositions",
  "Control character": "Caractère de contrôle", "Selection deleted": "Sélection supprimée",
};

const isC = (path) => /\.(c|cc|cpp|h|hpp|ino)$/.test(path);

function languageOf(path) {
  if (isC(path)) return CM.cpp();
  if (/\.ya?ml$/.test(path)) return CM.yaml();
  if (/\.json$/.test(path)) return CM.json();
  if (/\.py$/.test(path)) return CM.python();
  if (/\.ini$|sdkconfig/.test(path)) return CM.StreamLanguage.define(CM.properties);
  if (/CMakeLists\.txt$|\.cmake$/.test(path)) return CM.StreamLanguage.define(CM.cmake);
  return [];
}

const arduinoOptions = [
  ...ARDUINO.map(([name, insert, info]) => CM.snippetCompletion(insert, { label: name, type: "function", info, boost: 2 })),
  ...ARDUINO_WORDS.map((label) => ({ label, type: "constant" })),
];

// Not in a comment or a text
function inWords(state, pos) {
  for (let node = CM.syntaxTree(state).resolveInner(pos, -1); node; node = node.parent) {
    if (/Comment|String|CharLiteral/.test(node.name)) return true;
  }
  return false;
}

function arduinoWords(context) {
  const word = context.matchBefore(/[A-Za-z_][\w.]*/);
  if ((!word && !context.explicit) || inWords(context.state, context.pos)) return null;
  return { from: word ? word.from : context.pos, options: arduinoOptions, validFor: /^[\w.]*$/ };
}

const known = new Set([...ARDUINO.flatMap(([name]) => name.split(".")), ...ARDUINO_WORDS]);

function wordsOfFile(context) {
  const found = inWords(context.state, context.pos) ? null : CM.completeAnyWord(context);
  if (!found || !isC(code.path)) return found;
  return { ...found, options: found.options.filter((o) => !known.has(o.label)) };
}

// What an Arduino function does, under the mouse
function arduinoHint(view, pos) {
  const line = view.state.doc.lineAt(pos);
  for (const m of line.text.matchAll(/[A-Za-z_][\w.]*/g)) {
    const from = line.from + m.index;
    if (pos < from || pos > from + m[0].length) continue;
    const hit = ARDUINO.find(([name]) => name === m[0]);
    if (!hit || inWords(view.state, pos)) return null;
    return {
      pos: from, end: from + m[0].length, above: true,
      create() {
        const dom = document.createElement("div");
        dom.className = "code-hint";
        dom.textContent = hit[2];
        return { dom };
      },
    };
  }
  return null;
}

function codeTheme() {
  const t = CM.tags;
  const colours = CM.HighlightStyle.define([
    { tag: [t.keyword, t.typeName, t.processingInstruction, t.definition(t.propertyName), t.propertyName, t.definitionKeyword, t.modifier], color: "var(--key)" },
    { tag: [t.string, t.character, t.special(t.string)], color: "var(--str)" },
    { tag: [t.comment, t.meta], color: "var(--com)" },
    { tag: [t.number, t.bool, t.null, t.atom], color: "var(--num)" },
    { tag: [t.function(t.variableName), t.function(t.definition(t.variableName)), t.function(t.propertyName)], color: "var(--fun)" },
    { tag: t.heading, color: "var(--key)", fontWeight: "600" },
  ]);
  return CM.syntaxHighlighting(colours);
}

class CodeEditor {
  // changed(text): the person typed; moved(line): the cursor's line
  constructor(parent, { changed, moved }) {
    this.states = new Map();  // path -> EditorState, for the files not shown
    this.path = null;
    this.told = { changed, moved };
    this.quiet = false;       // the text changes, but not by the person's hand
    this.theme = codeTheme();
    this.view = new CM.EditorView({ parent, state: this.fresh("", "", true) });
  }

  fresh(path, text, readOnly = false) {
    const c = isC(path);
    return CM.EditorState.create({
      doc: text,
      extensions: [
        CM.lineNumbers(), CM.foldGutter(), CM.lintGutter(), CM.highlightActiveLineGutter(), CM.highlightActiveLine(),
        CM.highlightSpecialChars(), CM.history(), CM.drawSelection(), CM.dropCursor(),
        CM.EditorState.allowMultipleSelections.of(true), CM.rectangularSelection(), CM.crosshairCursor(),
        CM.EditorState.tabSize.of(4), CM.indentUnit.of("  "), CM.indentOnInput(),
        CM.bracketMatching(), CM.closeBrackets(), CM.highlightSelectionMatches(), CM.search({ top: true }),
        CM.autocompletion({ override: c ? [arduinoWords, wordsOfFile] : [wordsOfFile] }),
        c ? CM.hoverTooltip(arduinoHint) : [],
        languageOf(path), this.theme,
        CM.EditorState.phrases.of(PHRASES),
        CM.EditorState.readOnly.of(readOnly), CM.EditorView.editable.of(!readOnly),
        CM.EditorView.cspNonce.of(document.querySelector("script[nonce]").nonce),
        CM.EditorView.contentAttributes.of({ "aria-label": T("Texte du fichier"), spellcheck: "false" }),
        CM.keymap.of([
          { key: "Mod-Enter", run: () => true },  // the page's: it starts the run
          ...CM.closeBracketsKeymap, ...CM.completionKeymap, ...CM.lintKeymap, ...CM.searchKeymap,
          ...CM.historyKeymap, ...CM.foldKeymap, ...CM.defaultKeymap, CM.indentWithTab,
        ]),
        CM.EditorView.updateListener.of((u) => {
          if (u.docChanged && !this.quiet) this.told.changed(u.state.doc.toString());
          if (u.docChanged || u.selectionSet) this.told.moved(this.line());
        }),
      ],
    });
  }

  text() { return this.view.state.doc.toString(); }
  line() { const s = this.view.state; return s.doc.lineAt(s.selection.main.head).number; }

  // Shows a file with this text; the one shown before keeps its place
  open(path, text) {
    if (path !== this.path) {
      if (this.path !== null) this.states.set(this.path, this.view.state);
      this.view.setState(this.states.get(path) || this.fresh(path, text));
      this.states.delete(path);
      this.path = path;
      this.view.scrollDOM.scrollTop = 0;
      const { head } = this.view.state.selection.main;
      if (head) this.view.dispatch({ effects: CM.EditorView.scrollIntoView(head, { y: "center" }) });
    }
    this.replace(text);
    this.told.moved(this.line());
  }

  // The text changed elsewhere (the drawing writes domiot.yaml): only what differs moves
  replace(text) {
    const now = this.text();
    if (now === text) return;
    let from = 0, end = 0;
    const most = Math.min(now.length, text.length);
    while (from < most && now[from] === text[from]) from++;
    while (end < most - from && now[now.length - 1 - end] === text[text.length - 1 - end]) end++;
    this.quiet = true;
    this.view.dispatch({ changes: { from, to: now.length - end, insert: text.slice(from, text.length - end) } });
    this.quiet = false;
  }

  close() {
    if (this.path === null) return;
    this.states.set(this.path, this.view.state);
    this.path = null;
    this.view.setState(this.fresh("", "", true));
  }

  forget(path = null) {
    if (path === null) this.states.clear(); else this.states.delete(path);
    if (path === null || path === this.path) { this.path = null; this.view.setState(this.fresh("", "", true)); }
  }

  goTo(line, col = 1) {
    const { doc } = this.view.state;
    const at = doc.line(Math.min(Math.max(1, line), doc.lines));
    const pos = Math.min(at.from + col - 1, at.to);
    this.view.dispatch({ selection: { anchor: pos }, effects: CM.EditorView.scrollIntoView(pos, { y: "center" }) });
    this.view.focus();
  }

  // The problems of each file: Map path -> [{line, col, message, severity}]
  marks(byFile) {
    const spec = (state, path) => CM.setDiagnostics(state, (byFile.get(path) || []).filter((p) => p.line <= state.doc.lines).map((p) => {
      const at = state.doc.line(p.line);
      const text = at.text;
      const start = p.col ? Math.min(p.col - 1, text.length) : text.length - text.trimStart().length;
      const word = p.col ? /^\w+/.exec(text.slice(start)) : null;
      const from = at.from + start;
      const what = { severity: p.severity, message: p.message };
      if (!p.col) return { from, to: at.to, ...what };
      // Not on a word (a missing semicolon): the character before carries the mark
      if (word) return { from, to: from + word[0].length, ...what };
      const before = Math.max(at.from, from - 1);
      return { from: before, to: Math.min(before + 1, at.to), ...what };
    }));
    for (const [path, state] of this.states) this.states.set(path, state.update(spec(state, path)).state);
    if (this.path !== null) this.view.dispatch(spec(this.view.state, this.path));
  }

  measure() { this.view.requestMeasure(); }
}
