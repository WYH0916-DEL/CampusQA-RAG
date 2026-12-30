import { describe, expect, test } from 'vitest'

import {
  codePointLength,
  codePointToUtf16Index,
  sliceByCodePoints,
  utf16ToCodePointIndex,
} from '@/utils/textOffsets'

describe('textOffsets', () => {
  test('按 Unicode 码点而非 UTF-16 code unit 计数与换算', () => {
    const text = 'A😀转专业B'
    expect(text.length).toBe(7)
    expect(codePointLength(text)).toBe(6)
    expect(utf16ToCodePointIndex(text, 3)).toBe(2)
    expect(utf16ToCodePointIndex(text, 5)).toBe(4)
    expect(codePointToUtf16Index(text, 2)).toBe(3)
    expect(codePointToUtf16Index(text, 4)).toBe(5)
  })

  test('越界索引夹取且按码点切片不会劈开 emoji', () => {
    const text = '😀a😀'
    expect(codePointToUtf16Index(text, -1)).toBe(0)
    expect(codePointToUtf16Index(text, 99)).toBe(text.length)
    expect(utf16ToCodePointIndex(text, -5)).toBe(0)
    expect(utf16ToCodePointIndex(text, 99)).toBe(3)
    expect(sliceByCodePoints(text, 0, 1)).toBe('😀')
    expect(sliceByCodePoints(text, 1, 2)).toBe('a')
    expect(sliceByCodePoints(text, 2)).toBe('😀')
  })

  test('空串与纯中文边界稳定', () => {
    expect(codePointLength('')).toBe(0)
    expect(utf16ToCodePointIndex('', 0)).toBe(0)
    expect(codePointToUtf16Index('', 0)).toBe(0)
    expect(sliceByCodePoints('转专业', 1, 2)).toBe('专')
  })
})
