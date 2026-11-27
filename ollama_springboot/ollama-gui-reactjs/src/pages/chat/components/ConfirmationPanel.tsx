import { TaskStatus } from '../useChatLogic'

interface ConfirmationPanelProps {
  taskStatus : TaskStatus,
  subQuestions : string[],
  isConfirming : boolean,
  cancelPending ?: boolean,
  cancelDisabled ?: boolean,
  cancelLabel ?: string,
  onCancel ?: () => Promise<void>,
  taskId ?: string,
  onConfirm : () => Promise<void>
}

export default function ConfirmationPanel ({
  taskStatus,
  subQuestions,
  isConfirming,
  cancelPending, cancelDisabled, cancelLabel, onCancel,
  taskId,
  onConfirm
} : ConfirmationPanelProps) {
  if (taskStatus !== 'PENDING_CONFIRM') {
    return null
  }

  const hasSubQuestions = subQuestions.length > 0
  const canConfirm = !!taskId && !isConfirming && !cancelPending

  return (
    <div className='hitlPanel'>
      <div className='hitlPanelTitle'>Generated sub-questions, please confirm to continue</div>
      {hasSubQuestions && (
        <ul className='hitlQuestionList'>
          {subQuestions.map((question, idx) => (
            <li key={`${idx}-${question}`}>{question}</li>
          ))}
        </ul>
      )}
      {!hasSubQuestions && (
        <p className='systemMessage' style={{ marginBottom: 12 }}>
          Recovering pending sub-questions from backend...
        </p>
      )}
      {!taskId && (
        <p className='systemMessage' style={{ marginBottom: 12 }}>
          Task id missing, please refresh task state.
        </p>
      )}
      <button
        className='hitlConfirmButton'
        disabled={!canConfirm}
        onClick={() => { void onConfirm() }}
        type='button'
      >
        {isConfirming ? 'Confirming...' : 'Confirm and Continue'}
      </button>
      {onCancel && <button className='clarificationCancel' disabled={isConfirming || cancelDisabled}
        onClick={() => { void onCancel() }} type='button'>{cancelLabel}</button>}
    </div>
  )
}
