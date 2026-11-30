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

/// The answer as Pango markup: escaped, with bold and code spans.
pub fn markup(text: &str) -> String {
    let lines: Vec<String> = escape(text)
        .lines()
        .map(|line| pairs(&pairs(line, "**", "<b>", "</b>"), "`", "<tt>", "</tt>"))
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
}
