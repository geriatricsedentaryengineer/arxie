import re

_WRAPPERS = re.compile(
    r"\\(?:emph|textbf|textit|texttt|textsc|textrm|textsf|underline|mathrm|mathbf|mathit|mathsf|mathtt|"
    r"mathcal|mathbb|boldsymbol|text|mbox|operatorname|url|href\{[^{}]*\})\s*\{([^{}]*)\}"
)
_DROP = re.compile(r"\\(?:cite[tp]?|ref|eqref|label|footnote)\s*\{[^{}]*\}")
_GREEK = {
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ε", "varepsilon": "ε", "zeta": "ζ",
    "eta": "η", "theta": "θ", "lambda": "λ", "mu": "μ", "pi": "π", "rho": "ρ", "sigma": "σ", "tau": "τ",
    "phi": "φ", "varphi": "φ", "chi": "χ", "psi": "ψ", "omega": "ω", "Delta": "Δ", "Gamma": "Γ",
    "Lambda": "Λ", "Omega": "Ω", "Phi": "Φ", "Sigma": "Σ", "Theta": "Θ",
}
_SYMBOLS = {
    "times": "×", "approx": "≈", "sim": "∼", "leq": "≤", "le": "≤", "geq": "≥", "ge": "≥", "neq": "≠",
    "pm": "±", "cdot": "·", "infty": "∞", "rightarrow": "→", "to": "→", "leftarrow": "←", "ell": "ℓ",
    "ldots": "…", "dots": "…", "cdots": "…", "%": "%", "&": "&", "_": "_", "#": "#", "$": "$",
}
_KEEP_NAME = {"log", "exp", "max", "min", "sin", "cos", "tan", "arg", "lim", "sup", "inf", "det", "dim", "softmax"}
_COMMAND = re.compile(r"\\([A-Za-z]+|[%&_#$])")


def clean_latex(text: str) -> str:
    """Make arXiv titles/abstracts readable: unwrap \\emph{x}, drop \\cite{..}, $..$ math to plain text."""
    if "\\" not in text and "$" not in text and "`" not in text and "--" not in text:
        return text
    prev = None
    while prev != text:
        prev = text
        text = _WRAPPERS.sub(r"\1", text)
    text = _DROP.sub("", text)

    def command(m: re.Match) -> str:
        name = m.group(1)
        if name in _GREEK:
            return _GREEK[name]
        if name in _SYMBOLS:
            return _SYMBOLS[name]
        if name in _KEEP_NAME:
            return " " + name + " "
        return ""

    text = _COMMAND.sub(command, text)
    text = re.sub(r"(?<!\\)\$", "", text)
    text = re.sub(r"\^\{([^{}]*)\}", r"^\1", text)
    text = re.sub(r"_\{([^{}]*)\}", r"_\1", text)
    text = text.replace("{", "").replace("}", "")
    text = text.replace("---", "—").replace("--", "–").replace("``", "“").replace("''", "”").replace("~", " ")
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"\s+([.,;:)])", r"\1", text).replace("( ", "(")
    return text.strip()
