//! Showing the model's answers: the little Markdown it uses becomes bold and monospace.
//!
//! The answer is data, so it is escaped first: nothing in it can be read as markup. Only then are
//! `**bold**` and `` `code` `` turned into the two tags this file writes itself.

fn escape(text: &str) -> String {
    text.replace('&', "&amp;").replace('<', "&lt;").replace('>', "&gt;")
}

/// Replace pairs of `marker` on a line by an opening and a closing tag. A marker without a partner
/// on the same line, or with nothing between the pair, stays as typed.
fn pairs(line: &str, marker: &str, open: &str, close: &str) -> String {
    let parts: Vec<&str> = line.split(marker).collect();
    if parts.len() < 3 {
        return line.to_string();
    }
    let complete = (parts.len() - 1) / 2; // how many full pairs there are
    let mut out = String::new();
    for (i, part) in parts.iter().enumerate() {
        if i > 0 {
            let pair = (i - 1) / 2;
            let opening = (i - 1) % 2 == 0;
            let empty = parts[if opening { i } else { i - 1 }].is_empty();
            if pair < complete && !empty {
                out.push_str(if opening { open } else { close });
            } else {
                out.push_str(marker);
            }
        }
        out.push_str(part);
    }
    out
}

/// `*slanted*` inside a line: a star with a letter right inside it on both ends. A star with a
/// space beside it ("2 * 3 * 4") is a star.
fn italics(text: &str) -> String {
    let chars: Vec<char> = text.chars().collect();
    let star = |at: usize| chars[at] == '*' && (at == 0 || chars[at - 1] != '*') && (at + 1 >= chars.len() || chars[at + 1] != '*');
    let mut out = String::new();
    let mut at = 0;
    while at < chars.len() {
        if star(at) && at + 2 < chars.len() && !chars[at + 1].is_whitespace() {
            // A span never crosses a tag written for bold: the result must nest properly.
            let close = (at + 2..chars.len()).find(|&end| star(end) && !chars[end - 1].is_whitespace());
            if let Some(close) = close.filter(|&close| !chars[at + 1..close].contains(&'<')) {
                out.push_str("<i>");
                out.extend(&chars[at + 1..close]);
                out.push_str("</i>");
                at = close + 1;
                continue;
            }
        }
        out.push(chars[at]);
        at += 1;
    }
    out
}

/// `[words](https://address)` becomes "words (address)": shown, never something to click.
fn links(text: &str) -> String {
    let mut out = String::new();
    let mut rest = text;
    while let Some(open) = rest.find('[') {
        let after = &rest[open + 1..];
        let found = after.find("](").and_then(|middle| after[middle + 2..].find(')').map(|end| (middle, middle + 2 + end)));
        match found {
            Some((middle, end)) if !after[..middle].contains('[') && after[middle + 2..end].starts_with("http") && !after[middle + 2..end].contains(char::is_whitespace) => {
                out.push_str(&rest[..open]);
                out.push_str(&format!("{} ({})", &after[..middle], &after[middle + 2..end]));
                rest = &after[end + 1..];
            }
            _ => {
                out.push_str(&rest[..open + 1]);
                rest = after;
            }
        }
    }
    out + rest
}

/// What is not code on a line: links spelled out, then bold, then slanted.
fn emphasis(text: &str) -> String {
    italics(&pairs(&links(text), "**", "<b>", "</b>"))
}

/// One line's bold, slanted and code spans. What is between two backticks is code: shown in a
/// fixed-width face and otherwise left exactly as it is.
fn inline(line: &str) -> String {
    let parts: Vec<&str> = line.split('`').collect();
    let complete = (parts.len() - 1) / 2; // how many full pairs of backticks there are
    let code = |i: usize| i % 2 == 1 && (i - 1) / 2 < complete && !parts[i].is_empty();
    let mut out = String::new();
    for (i, part) in parts.iter().enumerate() {
        if i > 0 {
            let inside = if (i - 1) % 2 == 0 { i } else { i - 1 }; // the part this backtick opens or closes
            out.push_str(if code(inside) { if inside == i { "<tt>" } else { "</tt>" } } else { "`" });
        }
        if code(i) { out.push_str(part) } else { out.push_str(&emphasis(part)) }
    }
    out
}

/// The answer as Pango markup: escaped first (nothing in it can be read as markup), then the
/// Markdown a model uses in a chat: headings, list items, bold, slanted, code spans, links.
pub fn markup(text: &str) -> String {
    let lines: Vec<String> = escape(text)
        .lines()
        .map(|line| {
            let body = line.trim_start();
            let indent = &line[..line.len() - body.len()];
            let hashes = body.chars().take_while(|c| *c == '#').count();
            if (1..=6).contains(&hashes) && body[hashes..].starts_with(' ') {
                let title = inline(body[hashes..].trim());
                return if hashes <= 2 { format!("<span size=\"larger\"><b>{title}</b></span>") } else { format!("<b>{title}</b>") };
            }
            match body.strip_prefix("- ").or_else(|| body.strip_prefix("* ")) {
                Some(item) => format!("{indent}• {}", inline(item)),
                None => inline(line),
            }
        })
        .collect();
    lines.join("\n")
}

/// A piece of an answer: ordinary text, or a block of code between ``` lines.
#[derive(Debug, Clone, PartialEq)]
pub enum Part {
    Text(String),
    Code { language: String, body: String },
}

/// The answer cut into text and code blocks, in order. A block that is never closed runs to the
/// end. Empty pieces are left out; an answer without a block is one piece of text.
pub fn parts(text: &str) -> Vec<Part> {
    let (mut found, mut lines, mut code): (Vec<Part>, Vec<&str>, Option<String>) = (Vec::new(), Vec::new(), None);
    let mut close = |lines: &mut Vec<&str>, code: Option<String>| {
        let body = lines.join("\n");
        lines.clear();
        match code {
            Some(language) if !body.is_empty() => found.push(Part::Code { language, body }),
            None if !body.trim().is_empty() => found.push(Part::Text(body.trim_matches('\n').to_string())),
            _ => {}
        }
    };
    for line in text.lines() {
        match line.trim_start().strip_prefix("```") {
            Some(rest) => {
                // The same line opens a block (the word after it names the language) or closes one.
                let opening = code.is_none();
                close(&mut lines, code.take());
                if opening {
                    code = Some(rest.trim().chars().filter(|c| c.is_alphanumeric() || "+-#._".contains(*c)).take(20).collect());
                }
            }
            None => lines.push(line),
        }
    }
    close(&mut lines, code);
    found
}

/// An answer's markup as it is shown: code inside a sentence is set in the code face, on a slightly
/// lighter ground. (The answer was escaped before `markup` ran, so the only `<tt>` in it are the
/// ones this file wrote.)
pub fn shown(text: &str) -> String {
    markup(text).replace("<tt>", "<span font_family=\"JetBrainsMono Nerd Font, Adwaita Mono, monospace\" size=\"92%\" background=\"#171b22\"> ").replace("</tt>", " </span>")
}

/// The colours of code that do not follow her brain: text in quotes, comments, figures and names of values.
const CODE_STRING: &str = "#e6c98a";
const CODE_COMMENT: &str = "#59606e";
const CODE_VALUE: &str = "#9fc4ff";

/// How a language's code is read: what starts a comment, and its own words.
struct Grammar {
    /// Starts a comment that runs to the end of the line.
    line: &'static str,
    /// `/* … */` comments.
    block: bool,
    /// `$name` is a value (shells).
    dollar: bool,
    /// The first word of a command is coloured (shells).
    commands: bool,
    /// `'a` may be a name, not text in quotes (Rust).
    ticks: bool,
    words: &'static [&'static str],
}

fn grammar(language: &str) -> Option<Grammar> {
    let plain = Grammar { line: "#", block: false, dollar: false, commands: false, ticks: false, words: &[] };
    Some(match language.trim().to_ascii_lowercase().as_str() {
        "sh" | "bash" | "zsh" | "fish" | "shell" | "console" => Grammar {
            dollar: true,
            commands: true,
            words: &["if", "then", "else", "elif", "fi", "for", "while", "until", "do", "done", "case", "esac", "in", "function", "return", "exit", "local", "export", "read", "set", "end"],
            ..plain
        },
        "python" | "py" => Grammar {
            words: &["def", "class", "return", "if", "elif", "else", "for", "while", "in", "not", "and", "or", "import", "from", "as", "with", "try", "except", "finally", "raise", "pass", "break", "continue", "lambda", "yield", "async", "await", "None", "True", "False", "is", "del", "global", "assert"],
            ..plain
        },
        "toml" | "yaml" | "yml" | "ini" | "conf" | "dockerfile" | "makefile" | "ruby" | "rb" => Grammar { words: &["true", "false", "null", "yes", "no"], ..plain },
        "rust" | "rs" => Grammar {
            line: "//",
            block: true,
            ticks: true,
            words: &["fn", "let", "mut", "pub", "struct", "enum", "impl", "trait", "use", "mod", "match", "if", "else", "for", "while", "loop", "in", "return", "break", "continue", "const", "static", "self", "Self", "crate", "super", "where", "as", "ref", "move", "async", "await", "dyn", "type", "unsafe", "true", "false", "Some", "None", "Ok", "Err"],
            ..plain
        },
        "js" | "javascript" | "ts" | "typescript" | "jsx" | "tsx" | "json" | "c" | "h" | "cpp" | "c++" | "java" | "go" | "kotlin" | "swift" | "css" | "lua" | "qml" => Grammar {
            line: "//",
            block: true,
            words: &["function", "const", "let", "var", "return", "if", "else", "for", "while", "do", "switch", "case", "break", "continue", "default", "class", "new", "this", "import", "export", "from", "async", "await", "try", "catch", "finally", "throw", "typeof", "in", "of", "true", "false", "null", "undefined", "void", "int", "char", "float", "double", "bool", "struct", "enum", "static", "public", "private", "protected", "func", "package", "type", "interface", "defer", "go", "nil", "local", "then", "end"],
            ..plain
        },
        _ => return None,
    })
}

/// A block of code as Pango markup, coloured: the language's own words in `accent` (her brain's
/// colour, as `#rrggbb`), text in quotes, comments and figures in colours of their own. The code is
/// data: every piece of it is escaped, and the only tags are the spans written here. A language this
/// file does not know is shown as it is.
pub fn highlight(language: &str, code: &str, accent: &str) -> String {
    let Some(grammar) = grammar(language) else { return escape(code) };
    let span = |colour: &str, text: &str, slanted: bool| {
        format!("<span foreground=\"{colour}\"{}>{}</span>", if slanted { " font_style=\"italic\"" } else { "" }, escape(text))
    };
    let chars: Vec<char> = code.chars().collect();
    let text_of = |from: usize, to: usize| chars[from..to.min(chars.len())].iter().collect::<String>();
    let starts = |at: usize, with: &str| with.chars().enumerate().all(|(i, c)| chars.get(at + i) == Some(&c));
    let word = |c: char| c.is_alphanumeric() || c == '_';
    let mut out = String::new();
    let mut at = 0;
    let mut command = grammar.commands; // the next word starts a command
    while at < chars.len() {
        let c = chars[at];
        if starts(at, grammar.line) {
            let end = (at..chars.len()).find(|&i| chars[i] == '\n').unwrap_or(chars.len());
            out.push_str(&span(CODE_COMMENT, &text_of(at, end), true));
            at = end;
        } else if grammar.block && starts(at, "/*") {
            let end = (at + 2..chars.len()).find(|&i| starts(i, "*/")).map_or(chars.len(), |i| i + 2);
            out.push_str(&span(CODE_COMMENT, &text_of(at, end), true));
            at = end;
        } else if c == '"' || c == '`' || (c == '\'' && (!grammar.ticks || chars.get(at + 2) == Some(&'\'') || (chars.get(at + 1) == Some(&'\\') && chars.get(at + 3) == Some(&'\'')))) {
            // To the same mark again, on this line; a backslash keeps the next sign inside.
            let mut end = at + 1;
            while end < chars.len() && chars[end] != c && chars[end] != '\n' {
                end += if chars[end] == '\\' { 2 } else { 1 };
            }
            let end = (end + 1).min(chars.len());
            out.push_str(&span(CODE_STRING, &text_of(at, end), false));
            at = end;
            command = false;
        } else if grammar.dollar && c == '$' && chars.get(at + 1).is_some_and(|&next| word(next) || next == '{') {
            let mut end = at + 1;
            if chars[end] == '{' {
                end = (end..chars.len()).find(|&i| chars[i] == '}' || chars[i] == '\n').map_or(chars.len(), |i| i + 1);
            } else {
                while end < chars.len() && word(chars[end]) {
                    end += 1;
                }
            }
            out.push_str(&span(CODE_VALUE, &text_of(at, end), false));
            at = end;
            command = false;
        } else if c.is_ascii_digit() && (at == 0 || !(word(chars[at - 1]) || (grammar.commands && chars[at - 1] == '-'))) {
            let mut end = at;
            while end < chars.len() && (word(chars[end]) || chars[end] == '.') {
                end += 1;
            }
            out.push_str(&span(CODE_VALUE, &text_of(at, end), false));
            at = end;
            command = false;
        } else if word(c) {
            let mut end = at;
            while end < chars.len() && (word(chars[end]) || (grammar.commands && chars[end] == '-')) {
                end += 1;
            }
            let name = text_of(at, end);
            let own = grammar.words.contains(&name.as_str());
            if own || command { out.push_str(&span(accent, &name, false)) } else { out.push_str(&escape(&name)) }
            // After `do`, `then` and the like another command begins; after any other word it has begun.
            command = grammar.commands && own;
            at = end;
        } else {
            if grammar.commands && (c == '\n' || c == '|' || c == ';' || c == '&' || c == '(') {
                command = true;
            } else if !c.is_whitespace() {
                command = false;
            }
            out.push_str(&escape(&c.to_string()));
            at += 1;
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn an_answer_is_cut_into_text_and_code_blocks() {
        let answer = "Use this:\n```bash\nls -la\ncd /tmp\n```\nThen run it.";
        assert_eq!(
            parts(answer),
            vec![Part::Text("Use this:".into()), Part::Code { language: "bash".into(), body: "ls -la\ncd /tmp".into() }, Part::Text("Then run it.".into())]
        );
        assert_eq!(parts("no code here, only `a span`"), vec![Part::Text("no code here, only `a span`".into())]);
        assert_eq!(parts(""), vec![]);
    }

    #[test]
    fn odd_code_blocks_are_still_blocks_and_nothing_in_them_is_changed() {
        // Never closed: the rest is the block. Two in a row. An empty one is left out.
        assert_eq!(parts("```\nx = 1"), vec![Part::Code { language: String::new(), body: "x = 1".into() }]);
        assert_eq!(parts("```py\na\n```\n```\nb\n```").len(), 2);
        assert_eq!(parts("before\n```\n```\nafter"), vec![Part::Text("before".into()), Part::Text("after".into())]);
        // What is in a block is kept as it is: markup, stars, indentation.
        let Part::Code { body, language } = &parts("```<b>rust</b> extra\n  **x** <i>&\n```")[0] else { panic!() };
        assert_eq!((body.as_str(), language.as_str()), ("  **x** <i>&", "brustbextra")); // the language is only letters and digits
    }

    #[test]
    fn headings_lists_slanted_text_and_links_are_shown() {
        assert_eq!(markup("# Title\n## Smaller\n### Third"), "<span size=\"larger\"><b>Title</b></span>\n<span size=\"larger\"><b>Smaller</b></span>\n<b>Third</b>");
        assert_eq!(markup("- one\n  * two **bold**\n-not a list\n#hashtag"), "• one\n  • two <b>bold</b>\n-not a list\n#hashtag");
        assert_eq!(markup("this is *important*, and **this *too* here**"), "this is <i>important</i>, and <b>this <i>too</i> here</b>");
        assert_eq!(markup("2 * 3 * 4 and a*b"), "2 * 3 * 4 and a*b"); // stars with spaces, or without a partner, are stars
        assert_eq!(markup("see [the docs](https://example.org/a?b=1&c=2)"), "see the docs (https://example.org/a?b=1&amp;c=2)");
        assert_eq!(markup("[not a link](file) and [x] (y) and list[0](1)"), "[not a link](file) and [x] (y) and list[0](1)");
    }

    #[test]
    fn what_is_in_a_code_span_is_left_exactly_as_it_is() {
        assert_eq!(markup("run `ls *.md` and `a**b**c`"), "run <tt>ls *.md</tt> and <tt>a**b**c</tt>");
        assert_eq!(markup("`[x](https://y)` stays"), "<tt>[x](https://y)</tt> stays");
        assert_eq!(markup("a stray ` here and *this* still works"), "a stray ` here and <i>this</i> still works");
        // Every result is markup Pango accepts: tags are balanced whatever the model wrote.
        for odd in ["**a *b** c*", "*a **b* c**", "**this *too***", "*a `b* c`", "# **x", "## *a **b* c**", "- *", "[a](https://b", "***", "`*`*`", "*a*b*c*", "**a** *b **c** d*"] {
            let made = markup(odd);
            let mut open: Vec<&str> = Vec::new();
            let mut rest = made.as_str();
            while let Some(at) = rest.find('<') {
                let end = at + rest[at..].find('>').expect("a tag is closed");
                let tag = &rest[at + 1..end];
                match tag.strip_prefix('/') {
                    Some(name) => assert_eq!(open.pop(), Some(name), "{odd}: {made}"),
                    None => open.push(tag.split(' ').next().unwrap()),
                }
                rest = &rest[end + 1..];
            }
            assert!(open.is_empty(), "{odd}: {made}");
        }
    }

    #[test]
    fn bold_and_code_are_shown_as_such() {
        assert_eq!(markup("**13.4 GB of 30.5 GB** is free"), "<b>13.4 GB of 30.5 GB</b> is free");
        assert_eq!(markup("it is at `~/.config/hypr`"), "it is at <tt>~/.config/hypr</tt>");
        assert_eq!(markup("**a** and **b**"), "<b>a</b> and <b>b</b>");
        assert_eq!(markup("line one\n**two**"), "line one\n<b>two</b>");
    }

    #[test]
    fn anything_that_looks_like_markup_in_the_answer_is_only_text() {
        assert_eq!(markup("<b>hi</b> & <span size=\"99999\">x</span>"), "&lt;b&gt;hi&lt;/b&gt; &amp; &lt;span size=\"99999\"&gt;x&lt;/span&gt;");
        assert_eq!(markup("**<i>x</i>**"), "<b>&lt;i&gt;x&lt;/i&gt;</b>");
        assert_eq!(markup("a &amp; b"), "a &amp;amp; b");
    }

    #[test]
    fn markers_without_a_partner_stay_as_typed() {
        assert_eq!(markup("2 ** 3 is 8"), "2 ** 3 is 8");
        assert_eq!(markup("**bold** and a stray **"), "<b>bold</b> and a stray **");
        assert_eq!(markup("a ` alone"), "a ` alone");
        assert_eq!(markup("**starts here\nends** there"), "**starts here\nends** there"); // never across lines
        assert_eq!(markup("****"), "****");
        assert_eq!(markup(""), "");
    }

    #[test]
    fn the_tags_always_balance() {
        for text in ["**a** `b` **c", "`**x**`", "** ** **", "a**b**c**d**e", "```code```", "**`x`** `**y**`"] {
            let out = markup(text);
            assert_eq!(out.matches("<b>").count(), out.matches("</b>").count(), "{text} -> {out}");
            assert_eq!(out.matches("<tt>").count(), out.matches("</tt>").count(), "{text} -> {out}");
        }
    }

    /// What a reader sees: the markup without its tags, with the escaped signs back.
    fn seen(markup: &str) -> String {
        let mut out = String::new();
        let mut inside = false;
        for c in markup.chars() {
            match c {
                '<' => inside = true,
                '>' => inside = false,
                _ if !inside => out.push(c),
                _ => {}
            }
        }
        out.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")
    }

    #[test]
    fn code_in_a_sentence_gets_the_code_face_and_nothing_typed_becomes_a_tag() {
        let out = shown("run `ls <b>` now, not <tt>this</tt>");
        assert!(out.starts_with("run <span font_family=") && out.contains("> ls &lt;b&gt; </span> now"));
        assert!(out.ends_with("not &lt;tt&gt;this&lt;/tt&gt;"));
        assert_eq!(out.matches("<span").count(), 1);
    }

    #[test]
    fn coloured_code_reads_exactly_as_it_was_written() {
        let samples = [
            ("bash", "# keep seven\ncd \"$BACKUPS\" || exit 1\nls -1t *.tar.zst | tail -n +8 | while read old; do\n  gio trash \"$old\"\ndone\n"),
            ("rust", "fn main<'a>(x: &'a str) -> Option<char> { let c = 'x'; /* <b> */ Some(c) } // 1 < 2 && 3 > 2"),
            ("python", "def f(a):\n    return 'it\\'s' + \"<b>\" if a > 1.5e3 else None  # why & how"),
            ("json", "{\"a\": [1, 2.5, true, null], \"b\": \"</span>\"}"),
            ("", "<span foreground=\"red\">not mine</span> & more"),
            ("klingon", "<i>plain</i>"),
            ("sh", "echo \"never closed\necho ${HOME"),
        ];
        for (language, code) in samples {
            let marked = highlight(language, code, "#45e0a0");
            assert_eq!(seen(&marked), code, "{language}");
            // Nothing of the code is left as a tag: every tag is one of ours.
            for tag in marked.split('<').skip(1) {
                assert!(tag.starts_with("span foreground=\"#") || tag.starts_with("/span>"), "{language}: <{tag}");
            }
        }
    }

    #[test]
    fn a_languages_own_words_take_her_colour_and_the_rest_theirs() {
        let shell = highlight("bash", "cd \"$HOME\" | tail -n 8 # done", "#45e0a0");
        assert!(shell.contains("<span foreground=\"#45e0a0\">cd</span>"));
        assert!(shell.contains("<span foreground=\"#45e0a0\">tail</span>"));
        assert!(shell.contains(&format!("<span foreground=\"{CODE_STRING}\">\"$HOME\"</span>")));
        assert!(shell.contains(&format!("<span foreground=\"{CODE_VALUE}\">8</span>")));
        assert_eq!(highlight("sh", "ls -1t", "#45e0a0"), "<span foreground=\"#45e0a0\">ls</span> -1t"); // a switch is no figure
        assert!(shell.contains(&format!("<span foreground=\"{CODE_COMMENT}\" font_style=\"italic\"># done</span>")));
        let rust = highlight("rust", "let total = count + 1;", "#5aa8ff");
        assert!(rust.contains("<span foreground=\"#5aa8ff\">let</span>"));
        assert!(!rust.contains(">total<") && !rust.contains(">count<"));
        // A name inside a word is no word of the language, and a figure inside a name is no figure.
        assert_eq!(highlight("rust", "letter x2", "#5aa8ff"), "letter x2");
    }

    #[test]
    fn code_in_a_language_she_does_not_know_is_only_escaped() {
        assert_eq!(highlight("", "if a < b { }", "#45e0a0"), "if a &lt; b { }");
        assert_eq!(highlight("brainfuck", "+>&", "#45e0a0"), "+&gt;&amp;");
    }
}
