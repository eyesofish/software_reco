import { FormEvent, useRef, useState } from 'react'
import { Clarification, RoutingOption } from '~/entities/messages'
import { AppLanguage } from '~/services/language'

interface Props {
  clarification : Clarification,
  language : AppLanguage,
  busy : boolean,
  onSubmit : (answer : string, option ?: RoutingOption) => Promise<void>,
  onCancel : () => void | Promise<void>
}

export default function ClarificationPanel ({ clarification, language, busy, onSubmit, onCancel } : Props) {
  const [answer, setAnswer] = useState('')
  const actionInFlight = useRef(false)
  const [working, setWorking] = useState(false)
  const disabled = busy || working
  const zh = language === 'zh'
  const options = clarification.options || []
  const runAction = async (action : () => void | Promise<void>) => {
    if (busy || actionInFlight.current) return
    actionInFlight.current = true
    setWorking(true)
    try {
      const pending = action()
      if (pending) await pending
    } finally {
      actionInFlight.current = false
      setWorking(false)
    }
  }
  const submit = (option ?: RoutingOption) => {
    if (option || answer.trim()) void runAction(() => onSubmit(answer, option))
  }
  const handleSubmit = (event : FormEvent) => {
    event.preventDefault()
    submit()
  }
  return (
    <section aria-labelledby={`clarification-${clarification.clarification_id}`} className='hitlPanel clarificationPanel'>
      <h2 className='hitlPanelTitle' id={`clarification-${clarification.clarification_id}`}>
        {clarification.kind === 'routing'
          ? (zh ? '确认会话或补充需求' : 'Choose a conversation or add details')
          : (zh ? '补充信息后继续' : 'Add details to continue')}
      </h2>
      <p>{clarification.prompt}</p>
      <form onSubmit={handleSubmit}>
        <label>
          {zh ? '补充说明' : 'Additional details'}
          <textarea disabled={disabled} maxLength={4000} onChange={(event) => setAnswer(event.target.value)} value={answer} />
        </label>
        <div className='clarificationActions'>
          {options.map((option) => (
            <button className='hitlConfirmButton' disabled={disabled} key={`${option.kind}-${option.conversation_id || ''}`}
              onClick={() => submit(option)} type='button'>
              {option.kind === 'new' ? (zh ? '新建会话' : 'New conversation') : option.title}
            </button>
          ))}
          {!options.length && <button className='hitlConfirmButton' disabled={disabled || !answer.trim()} type='submit'>
            {zh ? '补充并继续' : 'Continue with details'}
          </button>}
          <button className='clarificationCancel' disabled={disabled} onClick={() => { void runAction(onCancel) }} type='button'>
            {clarification.kind === 'routing' ? (zh ? '返回编辑' : 'Back to editing') : (zh ? '取消此任务' : 'Cancel this task')}
          </button>
        </div>
      </form>
    </section>
  )
}
