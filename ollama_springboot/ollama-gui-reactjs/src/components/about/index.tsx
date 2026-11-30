import { ColumnContainer } from '~/components/containers'
import { I18N, useAppLanguage } from '~/services/language'
import './index.css'

export default function About () {
  const language = useAppLanguage()

  return (
    <ColumnContainer style={{ alignItems: 'center', minWidth: 0, padding: '8px', textAlign: 'center', width: '100%' }}>
      <link rel='stylesheet' href='https://fonts.googleapis.com/css2?family=Ma+Shan+Zheng&display=swap' />
      <p className='landingTitle'>{I18N[language].aboutDescription}</p>
    </ColumnContainer>
  )

}
