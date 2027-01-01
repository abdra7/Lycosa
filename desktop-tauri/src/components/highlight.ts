// The colors of code. It is its own file of the build, loaded with the first code block.

import { createLowlight } from "lowlight";
import bash from "highlight.js/lib/languages/bash";
import c from "highlight.js/lib/languages/c";
import cpp from "highlight.js/lib/languages/cpp";
import csharp from "highlight.js/lib/languages/csharp";
import css from "highlight.js/lib/languages/css";
import dart from "highlight.js/lib/languages/dart";
import diff from "highlight.js/lib/languages/diff";
import dockerfile from "highlight.js/lib/languages/dockerfile";
import dos from "highlight.js/lib/languages/dos";
import go from "highlight.js/lib/languages/go";
import ini from "highlight.js/lib/languages/ini";
import java from "highlight.js/lib/languages/java";
import javascript from "highlight.js/lib/languages/javascript";
import json from "highlight.js/lib/languages/json";
import kotlin from "highlight.js/lib/languages/kotlin";
import lua from "highlight.js/lib/languages/lua";
import markdown from "highlight.js/lib/languages/markdown";
import php from "highlight.js/lib/languages/php";
import powershell from "highlight.js/lib/languages/powershell";
import python from "highlight.js/lib/languages/python";
import r from "highlight.js/lib/languages/r";
import ruby from "highlight.js/lib/languages/ruby";
import rust from "highlight.js/lib/languages/rust";
import shell from "highlight.js/lib/languages/shell";
import sql from "highlight.js/lib/languages/sql";
import swift from "highlight.js/lib/languages/swift";
import typescript from "highlight.js/lib/languages/typescript";
import xml from "highlight.js/lib/languages/xml";
import yaml from "highlight.js/lib/languages/yaml";

const lowlight = createLowlight({ bash, c, cpp, csharp, css, dart, diff, dockerfile, dos, go, ini, java, javascript, json, kotlin, lua, markdown, php, powershell, python, r, ruby, rust, shell, sql, swift, typescript, xml, yaml });

/** A piece of code with its color, or more pieces in it. */
export type Piece = string | { className: string; children: Piece[] };

type Tree = ReturnType<typeof lowlight.highlight>["children"];
const pieces = (nodes: Tree): Piece[] =>
  nodes.flatMap((node): Piece[] =>
    node.type === "text" ? [node.value] : node.type === "element" ? [{ className: [node.properties["className"]].flat().join(" "), children: pieces(node.children) }] : []);

/** Null: a language that has no colors here. */
export const colored = (text: string, language: string): Piece[] | null =>
  lowlight.registered(language) ? pieces(lowlight.highlight(language, text).children) : null;
