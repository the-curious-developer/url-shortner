import facebook from '../images/icon-facebook.svg'
import instagram from '../images/icon-instagram.svg'
import logo from '../images/logo.svg'
import pinterest from '../images/icon-pinterest.svg'
import twitter from '../images/icon-twitter.svg'

const COLUMNS = {
  Features: ['Link Shortening', 'Branded Links', 'Analytics'],
  Resources: ['Blog', 'Developers', 'Support'],
  Company: ['About', 'Our Team', 'Careers', 'Contact'],
}
const SOCIAL = { Facebook: facebook, Twitter: twitter, Pinterest: pinterest, Instagram: instagram }

export default function Footer() {
  return (
    <footer className="footer">
      <div className="container footer-content">
        <img className="footer-logo" src={logo} alt="Shortly" width="121" height="33" />
        {Object.entries(COLUMNS).map(([title, items]) => (
          <div key={title} className="footer-column">
            <h2>{title}</h2>
            <ul>
              {items.map((item) => <li key={item}><a href="#">{item}</a></li>)}
            </ul>
          </div>
        ))}
        <ul className="social">
          {Object.entries(SOCIAL).map(([name, icon]) => (
            <li key={name}>
              {/* The icon is a mask, so CSS can change its colour on hover. */}
              <a href="#" aria-label={name} style={{ maskImage: `url("${icon}")` }} />
            </li>
          ))}
        </ul>
      </div>
      <p className="attribution">
        Challenge by{' '}
        <a href="https://www.frontendmentor.io?ref=challenge" target="_blank" rel="noreferrer">Frontend Mentor</a>.
        Coded by{' '}
        <a href="" target="_blank" rel="noreferrer">Curious Dev</a>.
      </p>
    </footer>
  )
}
