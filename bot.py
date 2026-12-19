
import ast
import asyncio
import multiprocessing
import re
import traceback

import sympy as sp

from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    ContextTypes,
    filters,
)


# ============================================================
# SETTINGS
# ============================================================

import os
TOKEN = os.environ["9223517280:AAEgX86FeEvyW-z398-WZH0KOWDlm93T-d8"]

SUM_TIMEOUT = 6
MAX_SUM_TERMS = 10000
MAX_EXPRESSION_LENGTH = 300

# Allowed variables
VARIABLES = {
    "x", "y", "z", "n", "t",
    "a", "b", "c", "k", "m"
}

# Mathematical constants
CONSTANTS = {
    "pi": sp.pi,
    "e": sp.E,
    "E": sp.E,
    "i": sp.I,
    "I": sp.I,
    "oo": sp.oo,
    "inf": sp.oo,
    "infinity": sp.oo,
}

# Allowed mathematical functions
FUNCTIONS = {
    "sqrt": sp.sqrt,
    "sin": sp.sin,
    "cos": sp.cos,
    "tan": sp.tan,
    "asin": sp.asin,
    "acos": sp.acos,
    "atan": sp.atan,
    "log": sp.log,
    "ln": sp.log,
    "exp": sp.exp,
    "abs": sp.Abs,
    "re": sp.re,
    "im": sp.im,
    "conjugate": sp.conjugate,
    "arg": sp.arg,
}


# ============================================================
# EXPRESSION PARSER
# Supports:
# 2x, 3(x+1), 2pi, 2 3, x^2, sin(x), etc.
# ============================================================

TOKEN_PATTERN = re.compile(
    r"\d+(?:\.\d*)?(?:[eE][+-]?\d+)?"
    r"|\.\d+(?:[eE][+-]?\d+)?"
    r"|[A-Za-z_]\w*"
    r"|\*\*|[+\-*/^(),%]"
)


def tokenize(expression):
    if len(expression) > MAX_EXPRESSION_LENGTH:
        raise ValueError("Expression is too long.")

    tokens = []
    position = 0

    for match in TOKEN_PATTERN.finditer(expression):
        skipped = expression[position:match.start()]

        if skipped.strip():
            raise ValueError(
                f"Invalid characters: {skipped}"
            )

        tokens.append(match.group())
        position = match.end()

    if expression[position:].strip():
        raise ValueError("Invalid expression.")

    if not tokens:
        raise ValueError("Empty expression.")

    return tokens


def prepare_expression(expression):
    tokens = tokenize(expression)

    # Convert ^ into Python's power operator.
    tokens = [
        "**" if token == "^" else token
        for token in tokens
    ]

    output = []

    for index, token in enumerate(tokens):

        if index > 0:
            previous = tokens[index - 1]

            previous_ends_value = (
                previous.replace(".", "", 1).isdigit()
                or previous.isidentifier()
                or previous == ")"
            )

            current_starts_value = (
                token.replace(".", "", 1).isdigit()
                or token.isidentifier()
                or token == "("
            )

            is_function_call = (
                previous in FUNCTIONS
                and token == "("
            )

            if (
                previous_ends_value
                and current_starts_value
                and not is_function_call
            ):
                output.append("*")

        output.append(token)

    return "".join(output)


def evaluate_ast(node):

    if isinstance(node, ast.Constant):
        if isinstance(node.value, (int, float)):
            return sp.sympify(node.value)

        raise ValueError("Invalid constant.")

    if isinstance(node, ast.Name):

        if node.id in CONSTANTS:
            return CONSTANTS[node.id]

        if node.id in VARIABLES:
            return sp.Symbol(node.id)

        raise ValueError(
            f"Unknown variable or constant: {node.id}"
        )

    if isinstance(node, ast.BinOp):

        left = evaluate_ast(node.left)
        right = evaluate_ast(node.right)

        operations = {
            ast.Add: lambda: left + right,
            ast.Sub: lambda: left - right,
            ast.Mult: lambda: left * right,
            ast.Div: lambda: left / right,
            ast.Pow: lambda: left ** right,
            ast.Mod: lambda: sp.Mod(left, right),
        }

        operation = operations.get(type(node.op))

        if operation is None:
            raise ValueError("Unsupported operator.")

        return operation()

    if isinstance(node, ast.UnaryOp):

        value = evaluate_ast(node.operand)

        if isinstance(node.op, ast.UAdd):
            return value

        if isinstance(node.op, ast.USub):
            return -value

        raise ValueError("Unsupported unary operator.")

    if isinstance(node, ast.Call):

        if not isinstance(node.func, ast.Name):
            raise ValueError("Invalid function.")

        function_name = node.func.id

        if function_name not in FUNCTIONS:
            raise ValueError(
                f"Unknown function: {function_name}"
            )

        if node.keywords:
            raise ValueError("Keyword arguments are not supported.")

        arguments = [
            evaluate_ast(argument)
            for argument in node.args
        ]

        return FUNCTIONS[function_name](*arguments)

    raise ValueError("Invalid expression.")


def parse_math(expression):
    prepared = prepare_expression(expression)

    try:
        tree = ast.parse(prepared, mode="eval")
    except SyntaxError:
        raise ValueError("Invalid expression syntax.")

    return evaluate_ast(tree.body)


# ============================================================
# ARGUMENT PARSER
# Supports semicolons or commas between arguments.
# Commas inside functions are preserved.
# ============================================================

def split_arguments(text):

    parts = []
    current = []
    depth = 0

    # Semicolons are the preferred separator.
    separator = ";" if ";" in text else ","

    for character in text:

        if character == "(":
            depth += 1

        elif character == ")":
            depth -= 1

            if depth < 0:
                raise ValueError("Mismatched parentheses.")

        if character == separator and depth == 0:
            parts.append("".join(current).strip())
            current = []
        else:
            current.append(character)

    if depth != 0:
        raise ValueError("Mismatched parentheses.")

    parts.append("".join(current).strip())

    return parts


def get_variable(name):

    name = name.strip()

    if name not in VARIABLES:
        raise ValueError(
            "Use a supported variable such as x, y, z or n."
        )

    return sp.Symbol(name)


def format_result(result):
    return str(result)


# ============================================================
# SUMMATION ENGINE
# Runs in a separate process to prevent freezing.
# ============================================================

def calculate_sum(expression):

    parts = split_arguments(expression)

    if len(parts) != 3 or not all(parts):
        raise ValueError(
            "Use: /sum lower ; upper ; expression\n"
            "Example: /sum 1 ; 10 ; 1/n^2"
        )

    lower_text, upper_text, expression_text = parts

    lower = parse_math(lower_text)
    upper = parse_math(upper_text)
    formula = parse_math(expression_text)

    symbols = formula.free_symbols

    if len(symbols) > 1:
        raise ValueError(
            "Your summation expression must contain "
            "only one summation variable."
        )

    if len(symbols) == 1:
        variable = next(iter(symbols))
    else:
        variable = sp.Symbol("n")

    # Prevent extremely large finite sums.
    if lower.is_integer and upper.is_integer:
        if lower.is_finite and upper.is_finite:

            count = int(upper - lower + 1)

            if count > MAX_SUM_TERMS:
                raise ValueError(
                    f"Too many terms. Maximum: {MAX_SUM_TERMS}."
                )

    result = sp.summation(
        formula,
        (variable, lower, upper)
    )

    if result.has(sp.Sum):
        return (
            "SymPy could not find a closed-form answer.\n"
            f"Unevaluated result: {result}"
        )

    return format_result(result)


def sum_worker(connection, expression):

    try:
        result = calculate_sum(expression)
        connection.send(("success", result))

    except Exception as error:
        connection.send(("error", str(error)))

    finally:
        connection.close()


def safe_sum(expression):

    context = multiprocessing.get_context("spawn")

    parent_connection, child_connection = context.Pipe(
        duplex=False
    )

    process = context.Process(
        target=sum_worker,
        args=(child_connection, expression)
    )

    process.start()
    child_connection.close()

    try:
        if parent_connection.poll(SUM_TIMEOUT):

            status, result = parent_connection.recv()

            process.join(timeout=1)

            if status == "success":
                return result

            raise ValueError(result)

        process.terminate()
        process.join()

        raise TimeoutError(
            "Summation exceeded the time limit."
        )

    finally:

        parent_connection.close()

        if process.is_alive():
            process.terminate()
            process.join()


# ============================================================
# CALCULATIONS
# ============================================================

def solve_equation(text):

    equations = split_arguments(text)

    parsed_equations = []

    for equation in equations:

        if "=" in equation:
            left, right = equation.split("=", 1)

            parsed_equations.append(
                sp.Eq(
                    parse_math(left),
                    parse_math(right)
                )
            )
        else:
            parsed_equations.append(
                sp.Eq(parse_math(equation), 0)
            )

    symbols = set()

    for equation in parsed_equations:
        symbols.update(equation.free_symbols)

    if not symbols:
        raise ValueError("No variables found.")

    return sp.solve(
        parsed_equations,
        sorted(symbols, key=str),
        dict=True
    )


def calculate_derivative(text):

    parts = split_arguments(text)

    if len(parts) not in (1, 2):
        raise ValueError(
            "Use: /diff expression ; variable"
        )

    expression = parse_math(parts[0])

    variable = (
        get_variable(parts[1])
        if len(parts) == 2
        else sp.Symbol("x")
    )

    return sp.diff(expression, variable)


def calculate_integral(text):

    parts = split_arguments(text)

    if len(parts) not in (1, 2):
        raise ValueError(
            "Use: /integrate expression ; variable"
        )

    expression = parse_math(parts[0])

    variable = (
        get_variable(parts[1])
        if len(parts) == 2
        else sp.Symbol("x")
    )

    return sp.integrate(expression, variable)


def calculate_limit(text):

    parts = split_arguments(text)

    if len(parts) != 3:
        raise ValueError(
            "Use: /limit expression ; variable ; point"
        )

    expression = parse_math(parts[0])
    variable = get_variable(parts[1])
    point = parse_math(parts[2])

    return sp.limit(expression, variable, point)


def calculate_complex(text):

    value = sp.simplify(parse_math(text))

    real = sp.simplify(sp.re(value))
    imaginary = sp.simplify(sp.im(value))
    modulus = sp.simplify(sp.Abs(value))
    argument = sp.simplify(sp.arg(value))
    conjugate = sp.simplify(sp.conjugate(value))

    return (
        f"Complex number: {value}\n\n"
        f"Real part: {real}\n"
        f"Imaginary part: {imaginary}\n"
        f"Modulus: {modulus}\n"
        f"Argument: {argument} radians\n"
        f"Conjugate: {conjugate}\n\n"
        f"Complex plane coordinates:\n"
        f"({real}, {imaginary})"
    )


def calculate(operation, text):

    if operation == "solve":
        return solve_equation(text)

    if operation == "diff":
        return calculate_derivative(text)

    if operation == "integrate":
        return calculate_integral(text)

    if operation == "limit":
        return calculate_limit(text)

    if operation == "simplify":
        return sp.simplify(parse_math(text))

    if operation == "factor":
        return sp.factor(parse_math(text))

    if operation == "expand":
        return sp.expand(parse_math(text))

    if operation == "complex":
        return calculate_complex(text)

    raise ValueError("Unknown operation.")


# ============================================================
# COMMAND HELP
# ============================================================

COMMAND_HELP = {

    "sum": (
        "SUMMATION\n\n"
        "Syntax:\n"
        "/sum lower ; upper ; expression\n\n"
        "Examples:\n"
        "/sum 1 ; 10 ; n\n"
        "/sum 1 ; 10 ; 1/n^2\n"
        "/sum 1 ; oo ; 1/n^2\n\n"
        "Use oo or inf for infinity.\n"
        "Maximum finite terms: 10000."
    ),

    "solve": (
        "EQUATION SOLVER\n\n"
        "Syntax:\n"
        "/solve equation\n\n"
        "Examples:\n"
        "/solve x^2 = 9\n"
        "/solve 2x + 5 = 15"
    ),

    "diff": (
        "DERIVATIVES\n\n"
        "Syntax:\n"
        "/diff expression ; variable\n\n"
        "Examples:\n"
        "/diff x^3 ; x\n"
        "/diff sin(x) ; x\n\n"
        "The variable is optional. Default: x."
    ),

    "integrate": (
        "INTEGRALS\n\n"
        "Syntax:\n"
        "/integrate expression ; variable\n\n"
        "Examples:\n"
        "/integrate x^2 ; x\n"
        "/integrate cos(x) ; x"
    ),

    "limit": (
        "LIMITS\n\n"
        "Syntax:\n"
        "/limit expression ; variable ; point\n\n"
        "Example:\n"
        "/limit sin(x)/x ; x ; 0"
    ),

    "simplify": (
        "SIMPLIFICATION\n\n"
        "Syntax:\n"
        "/simplify expression\n\n"
        "Example:\n"
        "/simplify (x^2-1)/(x-1)"
    ),

    "factor": (
        "FACTORING\n\n"
        "Syntax:\n"
        "/factor expression\n\n"
        "Example:\n"
        "/factor x^2 + 5x + 6"
    ),

    "expand": (
        "EXPANSION\n\n"
        "Syntax:\n"
        "/expand expression\n\n"
        "Example:\n"
        "/expand (x+2)^3"
    ),

    "complex": (
        "COMPLEX NUMBERS\n\n"
        "Syntax:\n"
        "/complex expression\n\n"
        "Examples:\n"
        "/complex 3+4i\n"
        "/complex 2-5i\n\n"
        "Returns real and imaginary parts,\n"
        "modulus, argument, conjugate,\n"
        "and complex-plane coordinates."
    ),
}


GUIDE = (
    "MATH SOLVER BOT V5\n\n"
    "Available commands:\n\n"
    "/solve - Solve equations\n"
    "/diff - Derivatives\n"
    "/integrate - Integrals\n"
    "/limit - Limits\n"
    "/sum - Summation\n"
    "/simplify - Simplify expressions\n"
    "/factor - Factor expressions\n"
    "/expand - Expand expressions\n"
    "/complex - Complex number analysis\n"
    "/functions - Supported functions\n"
    "/help - Show this guide\n\n"
    "Type a command without arguments to see its instructions.\n\n"
    "You can also send a mathematical expression directly."
)


# ============================================================
# TELEGRAM HANDLERS
# ============================================================

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):

    await update.effective_message.reply_text(GUIDE)


async def functions_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    message = (
        "SUPPORTED FUNCTIONS\n\n"
        "sqrt(x) - Square root\n"
        "sin(x) - Sine\n"
        "cos(x) - Cosine\n"
        "tan(x) - Tangent\n"
        "asin(x) - Inverse sine\n"
        "acos(x) - Inverse cosine\n"
        "atan(x) - Inverse tangent\n"
        "log(x) - Natural logarithm\n"
        "log(x, b) - Logarithm with base b\n"
        "ln(x) - Natural logarithm\n"
        "exp(x) - Exponential\n"
        "abs(x) - Absolute value\n"
        "re(x) - Real part\n"
        "im(x) - Imaginary part\n"
        "arg(x) - Complex argument\n"
        "conjugate(x) - Complex conjugate\n\n"
        "Constants:\n"
        "pi, e, i, oo, inf\n\n"
        "Operators:\n"
        "+  -  *  /  ^  %\n\n"
        "Implicit multiplication:\n"
        "2x, 3(x+1), 2pi, 2 3"
    )

    await update.effective_message.reply_text(message)


async def execute(update, context, operation):

    message = update.effective_message
    text = " ".join(context.args).strip()

    # IMPORTANT:
    # Empty commands show instructions instead of being parsed.

    if not text:

        help_text = COMMAND_HELP.get(
            operation,
            "No instructions available."
        )

        await message.reply_text(help_text)
        return

    try:

        if operation == "sum":

            result = await asyncio.to_thread(
                safe_sum,
                text
            )

        else:

            result = await asyncio.to_thread(
                calculate,
                operation,
                text
            )

        await message.reply_text(
            f"{operation.upper()} RESULT\n\n{format_result(result)}"
        )

    except TimeoutError as error:

        await message.reply_text(
            f"TIMEOUT\n\n{error}"
        )

    except Exception as error:

        await message.reply_text(
            f"ERROR\n\n{error}"
        )


def make_handler(operation):

    async def handler(update, context):
        await execute(update, context, operation)

    return handler


# Dedicated /sum handler.
# This is intentionally separate from the generic command loop.

async def sum_command(update, context):

    await execute(update, context, "sum")


async def direct_message(update, context):

    text = update.effective_message.text.strip()

    try:

        result = await asyncio.to_thread(
            sp.simplify,
            parse_math(text)
        )

        await update.effective_message.reply_text(
            f"RESULT\n\n{format_result(result)}"
        )

    except Exception as error:

        await update.effective_message.reply_text(
            f"ERROR\n\n{error}"
        )


# ============================================================
# MAIN
# ============================================================

def main():

    if TOKEN == "PASTE_YOUR_BOT_TOKEN_HERE":
        raise ValueError(
            "You must put your Telegram bot token in TOKEN."
        )

    app = Application.builder().token(TOKEN).build()

    # Main commands
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", start))
    app.add_handler(CommandHandler("guide", start))
    app.add_handler(CommandHandler("functions", functions_command))

    # Dedicated summation handler
    app.add_handler(CommandHandler("sum", sum_command))

    # Other calculation commands
    for command in COMMAND_HELP:

        if command == "sum":
            continue

        app.add_handler(
            CommandHandler(
                command,
                make_handler(command)
            )
        )

    # Ordinary text messages
    app.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND,
            direct_message
        )
    )

    print("MATH SOLVER BOT V5 STARTED")
    print("Dedicated /sum handler loaded.")

    app.run_polling()


if __name__ == "__main__":

    multiprocessing.freeze_support()
    main()
