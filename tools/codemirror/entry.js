// CodeMirror 6 as one file for the studio, which has no build step and loads nothing
// from the Internet: `npm ci && npm run build` writes src/domiot/data/ui/codemirror.js.
// The studio's own editor is src/domiot/data/ui/code.js; it finds these names in CM.
export { EditorState, Compartment } from "@codemirror/state";
export {
  EditorView, keymap, lineNumbers, highlightActiveLine, highlightActiveLineGutter,
  highlightSpecialChars, drawSelection, dropCursor, rectangularSelection, crosshairCursor,
  hoverTooltip,
} from "@codemirror/view";
export { defaultKeymap, history, historyKeymap, indentWithTab } from "@codemirror/commands";
export {
  HighlightStyle, StreamLanguage, bracketMatching, foldGutter, foldKeymap, indentOnInput,
  indentUnit, syntaxHighlighting, syntaxTree,
} from "@codemirror/language";
export { search, searchKeymap, highlightSelectionMatches } from "@codemirror/search";
export {
  autocompletion, closeBrackets, closeBracketsKeymap, completeAnyWord, completionKeymap, snippetCompletion,
} from "@codemirror/autocomplete";
export { lintGutter, lintKeymap, setDiagnostics } from "@codemirror/lint";
export { cpp } from "@codemirror/lang-cpp";
export { json } from "@codemirror/lang-json";
export { python } from "@codemirror/lang-python";
export { properties } from "@codemirror/legacy-modes/mode/properties";
export { cmake } from "@codemirror/legacy-modes/mode/cmake";
export { tags } from "@lezer/highlight";

import { cppLanguage } from "@codemirror/lang-cpp";
import { LanguageSupport } from "@codemirror/language";
import { yamlLanguage } from "@codemirror/lang-yaml";
import { parseMixed } from "@lezer/common";

// YAML whose "|-" blocks are C++: ESPHome's lambdas
export function yaml() {
  const wrap = parseMixed((node) => (node.name === "BlockLiteralContent" ? { parser: cppLanguage.parser } : null));
  return new LanguageSupport(yamlLanguage.configure({ wrap }));
}
