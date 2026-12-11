/**
 * Language-aware Text and TextInput.
 *
 * Devanagari (Marathi) glyphs carry matras above and below the line, so at the same font size
 * Marathi looks much bigger than English. These drop-in replacements for React Native's
 * Text / TextInput look at the words being shown and size them by language:
 *   - Marathi text  -> slightly smaller (FontScale.mr)
 *   - English text  -> slightly bigger  (FontScale.en)
 *   - numbers / emoji only -> unchanged
 * The scale is applied to the style's own fontSize (and lineHeight for English, so lines never
 * clip). Marathi keeps its original lineHeight, which leaves room for the matras.
 * Every screen imports Text/TextInput from here, so the rule is the same across the app.
 */
import React, { createContext, forwardRef, useContext } from 'react';
import {
  StyleSheet,
  Text as RNText,
  TextInput as RNTextInput,
  TextInputProps,
  TextProps,
  TextStyle,
} from 'react-native';

/** Font size multipliers per language. Tune here to change the whole app. */
export const FontScale = { en: 1.08, mr: 0.88 } as const;

/** React Native's default size when a style does not set fontSize. */
const DEFAULT_FONT_SIZE = 14;

const DEVANAGARI = /[ऀ-ॿ]/g;
const LATIN = /[A-Za-z]/g;

export type TextLang = 'en' | 'mr' | null;

/** Which language a piece of text is mostly written in (null = no letters, e.g. "42" or "⭐"). */
export const detectTextLang = (text: string): TextLang => {
  if (!text) return null;
  const mr = text.match(DEVANAGARI)?.length ?? 0;
  const en = text.match(LATIN)?.length ?? 0;
  if (!mr && !en) return null;
  return mr >= en ? 'mr' : 'en';
};

/** The plain text inside children (strings, numbers and nested <Text> elements). */
const collectText = (children: React.ReactNode, depth = 0): string => {
  if (children === null || children === undefined || typeof children === 'boolean') return '';
  if (typeof children === 'string' || typeof children === 'number') return String(children);
  if (Array.isArray(children)) return children.map((c) => collectText(c, depth)).join('');
  if (depth < 3 && React.isValidElement(children)) {
    return collectText((children.props as { children?: React.ReactNode })?.children, depth + 1);
  }
  return '';
};

const round = (n: number) => Math.round(n * 10) / 10;

/** Style overrides that resize `style` for the language of `text`. */
export const languageFontStyle = (
  style: TextProps['style'],
  text: string,
  nested: boolean
): TextStyle | null => {
  const lang = detectTextLang(text);
  if (!lang) return null;
  const flat = (StyleSheet.flatten(style) || {}) as TextStyle;
  // A nested <Text> without its own size inherits the (already resized) size of its parent.
  if (typeof flat.fontSize !== 'number' && nested) return null;
  const base = typeof flat.fontSize === 'number' ? flat.fontSize : DEFAULT_FONT_SIZE;
  const scale = FontScale[lang];
  const out: TextStyle = { fontSize: round(base * scale) };
  if (lang === 'en' && typeof flat.lineHeight === 'number') out.lineHeight = round(flat.lineHeight * scale);
  return out;
};

const InsideText = createContext(false);

export const Text = forwardRef<RNText, TextProps>(function Text(props, ref) {
  const nested = useContext(InsideText);
  const extra = languageFontStyle(props.style, collectText(props.children), nested);
  const el = <RNText ref={ref} {...props} style={extra ? [props.style, extra] : props.style} />;
  return nested ? el : <InsideText.Provider value={true}>{el}</InsideText.Provider>;
});

export const TextInput = forwardRef<RNTextInput, TextInputProps>(function TextInput(props, ref) {
  // Size by what has been typed; before that, by the placeholder.
  const text = props.value || props.defaultValue || props.placeholder || '';
  const extra = languageFontStyle(props.style, text, false);
  return <RNTextInput ref={ref} {...props} style={extra ? [props.style, extra] : props.style} />;
});
