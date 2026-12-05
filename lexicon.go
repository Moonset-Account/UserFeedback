package badgetable

// Lexicon 是印刷符号到口述词串的对照表。
//
// 键为印刷符号（单个 Unicode 字符），值为该符号的 1~3 种读法；
// 每种读法是一个非空的词序列（如 {"dixie"} 或 {"niner","zero"}）。
type Lexicon map[rune][][]string

// Validate 校验词表是否满足题面约束：至少一个符号、每个符号 1~3 种
// 读法、每种读法至少含一个词且每个词非空。
func (l Lexicon) Validate() error {
	if len(l) == 0 {
		return ErrEmptyLexicon
	}
	for _, prons := range l {
		if len(prons) == 0 {
			return ErrEmptyPronunciation
		}
		if len(prons) > 3 {
			return ErrTooManyPronunciations
		}
		for _, seq := range prons {
			if len(seq) == 0 {
				return ErrEmptyPronunciation
			}
			for _, w := range seq {
				if w == "" {
					return ErrEmptyWord
				}
			}
		}
	}
	return nil
}

// maxWordCount 返回词表中最长口述词串的词数。
func (l Lexicon) maxWordCount() int {
	k := 0
	for _, prons := range l {
		for _, seq := range prons {
			if len(seq) > k {
				k = len(seq)
			}
		}
	}
	return k
}
