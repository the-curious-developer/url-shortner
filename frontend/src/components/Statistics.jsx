import brandIcon from '../images/icon-brand-recognition.svg'
import recordsIcon from '../images/icon-detailed-records.svg'
import customizableIcon from '../images/icon-fully-customizable.svg'

const CARDS = [
  {
    icon: brandIcon,
    title: 'Brand Recognition',
    text: 'Boost your brand recognition with each click. Generic links don’t mean a thing. Branded links help instil confidence in your content.',
  },
  {
    icon: recordsIcon,
    title: 'Detailed Records',
    text: 'Gain insights into who is clicking your links. Knowing when and where people engage with your content helps inform better decisions.',
  },
  {
    icon: customizableIcon,
    title: 'Fully Customizable',
    text: 'Improve brand awareness and content discoverability through customizable links, supercharging audience engagement.',
  },
]

export default function Statistics() {
  return (
    <section id="features" className="statistics container">
      <h2>Advanced Statistics</h2>
      <p className="statistics-intro">
        Track how your links are performing across the web with our advanced statistics dashboard.
      </p>
      <div className="cards">
        {CARDS.map(({ icon, title, text }) => (
          <article key={title} className="card">
            <div className="card-icon"><img src={icon} alt="" /></div>
            <h3>{title}</h3>
            <p>{text}</p>
          </article>
        ))}
      </div>
    </section>
  )
}
