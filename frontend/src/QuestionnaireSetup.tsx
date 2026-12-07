import type { Choice, SetupSuggestion, SuggestedChoice } from './types'
import { translate, type Language } from './i18n'

type Props = {
  language: Language; products: Choice[]; respondents: Choice[]
  product: string; moreProducts: string[]; respondent: string
  onProduct: (value: string) => void; onMoreProducts: (values: string[]) => void
  onRespondent: (value: string) => void
  suggestion: SetupSuggestion | null; suggesting: boolean
}

/** Product and responding company, with what the form itself suggests (never applied without showing it). */
export default function QuestionnaireSetup({ language, products, respondents, product, moreProducts, respondent,
  onProduct, onMoreProducts, onRespondent, suggestion, suggesting }: Props) {
  const t = (key: Parameters<typeof translate>[1]) => translate(language, key)
  const suggestedProduct = suggestion?.products.length === 1 ? suggestion.products[0] : null
  const suggestedIds = suggestion?.products.map(item => item.id) ?? []
  const chosenIds = [product, ...moreProducts]
  const allSuggestedChosen = suggestedIds.length > 1 && suggestedIds.every(id => chosenIds.includes(id))
  const addable = products.filter(item => !chosenIds.includes(item.id))
  const label = (id: string) => products.find(item => item.id === id)?.label ?? id
  const nothingFound = suggestion && !suggestion.respondent && suggestion.products.length === 0
  return <section className="setup-card" aria-labelledby="setup-title">
    <div className="setup-head">
      <h2 id="setup-title">{t('setupTitle')}</h2>
    </div>
    {suggesting && <p className="setup-status" role="status"><span className="spinner" aria-hidden="true" />{t('readingForm')}</p>}
    {!suggesting && nothingFound && <p className="setup-status muted" role="status">{t('noSuggestion')}</p>}
    {!suggesting && suggestion?.issues.includes('setup_suggestion_read_start_only') && <p className="setup-status muted" role="status">{t('suggestionReadStart')}</p>}
    <div className="field-grid">
      <div className="field">
        <label htmlFor="setup-product">{t('product')}</label>
        <select id="setup-product" value={product} onChange={event => onProduct(event.target.value)}>
          <option value="">{t('generalQuestionnaire')}</option>
          {products.map(item => <option key={item.id} value={item.id}>{item.label}</option>)}
        </select>
        {suggestedProduct && <Hint item={suggestedProduct} current={product} onUse={onProduct} language={language} />}
      </div>
      <div className="field">
        <label htmlFor="setup-respondent">{t('respondingCompany')}</label>
        <select id="setup-respondent" value={respondent} onChange={event => onRespondent(event.target.value)}>
          {respondents.map(item => <option key={item.id} value={item.id}>{item.label}</option>)}
        </select>
        {suggestion?.respondent && <Hint item={suggestion.respondent} current={respondent} onUse={onRespondent} language={language} />}
      </div>
    </div>
    {product && <div className="setup-products">
      <span id="more-products-label">{t('moreProducts')}</span>
      {moreProducts.map(id => <span key={id} className="chip selected">{label(id)}
        <button type="button" className="chip-remove" aria-label={`${t('removeProduct')}: ${label(id)}`}
          onClick={() => onMoreProducts(moreProducts.filter(item => item !== id))}>×</button></span>)}
      {addable.length > 0 && moreProducts.length < 8 && <select aria-labelledby="more-products-label" value=""
        className="chip-select" onChange={event => event.target.value && onMoreProducts([...moreProducts, event.target.value])}>
        <option value="">{t('addProduct')}</option>
        {addable.map(item => <option key={item.id} value={item.id}>{item.label}</option>)}
      </select>}
    </div>}
    {suggestion && suggestion.products.length > 1 && <p className={`suggestion-hint ${allSuggestedChosen ? 'applied' : ''}`}>
      <span aria-hidden="true">✦</span>
      <span>{t('formNamesProducts')} {suggestion.products.map(item => item.label).join(', ')}
        {' · '}<q>{suggestion.products.map(item => item.quote).join(' / ')}</q></span>
      {!allSuggestedChosen && <button type="button" className="text-button" onClick={() => {
        onProduct(suggestedIds[0]); onMoreProducts(suggestedIds.slice(1))
      }}>{t('useSuggestion')}</button>}
    </p>}
  </section>
}

function Hint({ item, current, onUse, language }: {
  item: SuggestedChoice; current: string; onUse: (value: string) => void; language: Language
}) {
  const t = (key: Parameters<typeof translate>[1]) => translate(language, key)
  const applied = current === item.id
  return <p className={`suggestion-hint ${applied ? 'applied' : ''}`}>
    <span aria-hidden="true">✦</span>
    <span>{t('suggestedFromForm')}{applied ? '' : `: ${item.label}`} · <q>{item.quote}</q></span>
    {!applied && <button type="button" className="text-button" onClick={() => onUse(item.id)}>{t('useSuggestion')}</button>}
  </p>
}
