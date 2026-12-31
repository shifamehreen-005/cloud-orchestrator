"""Words that stay readable in a message about a password. Every other word in it is hidden.

Only words people need to describe an app belong here. Leave out anything that makes a likely
password: pets, colours, seasons, names, places, teams. Lower case, without accents.
"""

ENGLISH = """
a an the this that these those it its it's i i'm i'd i'll i've me my mine myself we we're we'd we'll our ours us you you're you'll
your yours he she him her his they them their theirs one ones someone somebody anyone anybody everyone everybody nobody
something anything everything nothing who whom whose what what's which when where why how there there's here here's that's
is isn't are aren't am was wasn't were weren't be been being do don't does doesn't did didn't done have haven't has hasn't had having
can can't cannot could couldn't will won't would wouldn't shall should shouldn't may might must mustn't
and or but nor so if then than because while until unless though although as at by for from in into of off on onto out over
to too under up down with within without about above after again against all almost alone along already also always am among
another any around away back before behind below between beside both each either else enough even ever every except few
first second third last next final five four three two six seven eight nine ten zero half once twice
further here instead just least less like likely more most much many never no none not now nowhere often only other others own per
perhaps maybe please quite rather really same several since some soon still such through together toward very via well yet
yes yep yeah yup ok okay sure nope thanks thank sorry hi hello hey
add adds added adding allow allows allowed allowing answer answers approve approved approves accept accepts agree agreed ask asked
asking asks become begin block blocked bring build building builds built buy call called calling calls cancel change changed changes changing
check checked checking checks choose chosen clean close closed come comes connect connected connecting connects contain contains copy
cost costs count create created creates creating cut decide delete deleted deletes deleting deploy deployed depends describe describing
download draw drop edit email emails emailed enable enter entered enters erase exist exists expire expired expires explain export
fail failed fails fill find finish finished fix follow forget forgets forgot forgotten found get gets getting give given gives giving go
goes going gone got grant grants grow guess handle happen happens help hide hidden hold holds host hosting import include includes
install invent join joins keep keeping keeps kept know known knows leave left let lets let's list listed lists listen live load log logs logged
logging look looking looks lose lost made make makes making manage manages mean means meant move moved name named names need needed needs
notify offer open opened opens order pass passed paste pay pick picked picks plan planned plans prefer print process proceed protect
provide public publish pull put puts read reading reads receive record recorded records recover register registers registered
remember remembers remind remove removed removes rename replace replaces replaced request requests require required requires reset
resets restart return returns review reviews rotate run running runs save saved saves saving say said says schedule search secure
see seen select sell send sending sends sent serve serves set sets setting settings setup share shared shares show shown shows
sign signs signed signing sign-up sign-ups signup signups sign-in log-in skip sleep start started starts stay stays stop stopped
stops store stored stores storing submit submits subscribe suggest support switch take taken takes talk tell tells test tested
testing tests think track tracks train try trying turn type typed types typing understand undo update updated updates upload
uploaded uploading uploads use used uses using verify view views visit visits wait waiting waits want wanted wants warn watch
work working works write writes writing written
access account accounts action actions activity address addresses admin admins administrator age alert alerts amount analysis analytics
api apis app apps application applications area article articles attachment auth authentication authorization autoscaling backend backup
backups balance bill billing bills blob booking bookings box boxes browser bucket buckets budget bug bugs business button calendar card cards
case cases category chart charts chat class classes client clients clock cloud cluster clusters code codes collection column columns
command comment comments company computer computers config configuration confirmation connection console contact contacts container
containers content contents copies course cpu customer customers daily dashboard dashboards data database databases dataset datasets date dates
day days db default delivery demo desk detail details device devices diagram disk document documents doc docs domain dorm draft editor
employee employees endpoint engine entry entries environment error errors event events example examples feature features feedback field fields
file files firewall folder folders form forms free frontend function functions gallery gb group groups guest guests health history home
hour hours id ids idea image images index info information infrastructure input instance instances inventory invoice invoices item items
job jobs kind kinds label labels launch layer level limit limits line lines link links listener location locker login logins logo logout
machine machines mail mailbox manager manual map maximum mb meeting member members memory menu message messages messaging metric metrics
minimum minute minutes mobile model models monitor monitoring month monthly months network networks news newsletter note notes
notification notifications number numbers object objects office online operator option options orders organization output owner package page
pages paper part parts payment payments people permission permissions person phone photo photos picture pictures piece pieces pipeline
place places platform policy port ports post posts prefix price prices private problem product products profile profiles project projects purpose
question questions queue reader reason receipt receipts recipe recipes region registration reminder reminders repo report reports
repository resource resources result results role roles room row rows rule rules safe safely safety sample scale school score script security
server servers service services session sessions shop shopping site sites size sizes sms snapshot software sort source space staff
stage state status step steps storage storefront stuff student students subscription subscriptions summary system systems table tables
tag tags task tasks team teams template text texts thing things ticket tickets time times title today tomorrow tool tools topic topics total
traffic transaction transactions trial url urls user users username usernames value values version versions video videos virtual visitor
visitors vm vms volume warning web website websites week weekly weeks word words worker workflow world year years yesterday zone zones
lost-and-found to-do todo e-commerce ecommerce read-only end-to-end
whoever whatever whichever whenever anywhere somewhere sometimes itself yourself everyday during across along apart ahead forward
receives listens spot repeated invented leads paid billed erased removal fits belongs plain-text sync synced listening finds spots finding tells wants tries lets takes gives sees looks happens appears appear carry covers describes explains
reach reached matches match reload repeat repeats respond reply replies reviewed reviewing reserve reserved book books booked sorted sort filter
sells sell seller sellers buyers buyer teacher teachers parents children friend friends family neighbours neighbors volunteers coaches
school's club clubs menus prices offers offer order's delivery deliveries kitchen restaurant bakery cafe salon clinic library gym studio
travel trip trips tour tours recipe album albums song songs game games score scores vote votes poll polls survey surveys quiz
connect connector channel channels topic's subscriber subscribers publisher publishers writer writers reader's readers owner's owners
deployment deployments install installed connected disabled enabled activate activated private-only public-facing worldwide internet online offline
background batch branch cache cookie cookies cron pipeline pipelines queue's replica replicas repos shell stream streaming
training model's prediction predictions chatbot assistant search-bar inside outside top bottom middle side start-up
plain exact fixed flat existing following missing supported unknown visible private-key public-key
money pricing cents dollars euros pounds seconds spreadsheet spreadsheets attachments logins inbox
able active actual additional automatic automatically available bad basic best better big bigger biggest broken cheap cheaper cheapest
clear common complete correct current currently different difficult direct directly easily easy empty encrypted extra fast faster full
general good great hard important internal large larger later latest local long longer main missing modern multiple necessary new newer
normal old older optional possible previous private quick quickly random ready real recent right secret secrets separate short
shorter simple simply single slow small smaller smallest special specific strong stronger temporary tiny unique unused usual usually valid weak
whole wide wrong separately securely properly exactly
password passwords passphrase passphrases passcode passcodes pin pins key keys token tokens credential credentials keyboard primary foreign
google gemini gcp gcloud firestore pubsub pub/sub bigquery kubernetes gke vertex ai dataflow dataproc postgres postgresql mysql sql
sqlserver iam vpc docker nginx grafana redis wordpress python java node html css json csv pdf http https tcp ssh dns ip ssl
compute monitoring artifact registry autopilot helm terminal debian linux windows e2-micro e2-small e2-medium db-f1-micro
europe usa america asia australia spanish english
"""

SPANISH = """
el la los las lo un una unos unas al del de y e o u ni que quien quienes cual cuales cuando donde como cuanto cuanta cuantos porque pues
si no nunca siempre tambien tampoco ya aun todavia muy mas menos mucho mucha muchos muchas poco poca pocos algo alguien algun alguna
algunos nada nadie ningun ninguno ninguna todo toda todos todas otro otra otros otras mismo misma cada solo sola
yo tu tus el ella nosotros ellos ellas usted ustedes me te se nos les le mi mis su sus nuestro nuestra mio mia
a ante bajo con contra desde durante en entre hacia hasta para por segun sin sobre tras aqui ahi alli asi antes despues luego ahora hoy
ayer manana primero primera segundo segunda ultimo ultima siguiente
es son soy eres somos era eran fue fueron ser sea sean sera seran seria esta estan estoy estaba estar este esto estos estas ese esa eso esos esas
ha han he hay haber habia va van voy vamos ir a tiene tienen tengo tenemos tener tenia tenga puede pueden puedes puedo podemos poder pueda podria
debe deben deberia quiero quiere quieren querer quisiera necesito necesita necesitan necesitamos necesitar hace hacen hago hacer haz haga
da dan dar dame dale deja dejar dejes deje pon ponle poner pone ponlo quita quitar quitale saca sacar di dime decir dice
agrega agregar anade anadir añadir abre abrir acepta aceptar acepto apruebo aprobar avisa avisar avisame aviso avisos ayuda ayudar borra borrar
busca buscar cambia cambiar cambio cancela cancelar cierra cerrar comparte compartir comprueba conecta conectar construir construye copia copiar
copias crea crear creo cuesta costo costos coste elimina eliminar entra entrar entran entrara enviar envia envie escribe escribir escribio escribi
espera esperar explica funciona funcionar guarda guardar guardado guardada guardo guardas guardes hacerlo incluye iniciar inicia inicio
instala lee leer lista listas llama llamada llamadas llamado llamados llamar llamalo manda mandar mira mostrar muestra mueve necesaria
necesario olvida olvidar olvido olvidan paga pagar permite permitir pide pedir pega pegar probar prueba publica publicar publico puse recibe recibir recuerda
recuerde recordar registra registrar registro registros reinicia restablecer rota sabe saber se sube subir suben tomar usa usar uso usan ver vea vean ve
vende vender vuelve
acceso aplicacion aplicaciones app archivo archivos base bases boton caja cambios carpeta casilla cita citas clave claves cliente clientes
codigo comentario comentarios contrasena contrasenas correo correos cosa cosas cubo cubos cuenta cuentas datos deposito depositos dia dias
direccion direcciones documento documentos ejemplo empleados empresa equipo error estado evento eventos foto fotos fecha forma formulario
grupo hora horas imagen imagenes informacion inscripciones inventario invitados llave llaves lugar maquina maquinas mensaje mensajes mes
meses minutos nombre nombres nota notas notificaciones nube numero pagina paginas pago pagos panel parte pedido pedidos permiso permisos persona personas
pieza piezas plan planes pregunta problema producto productos proyecto recordatorio red redes regalo region reservas respuesta
secreto secretos seguridad semana servicio servicios servidor servidores sesion sistema sitio subscripcion suscripcion suscripciones tabla tablas tarea
tareas telefono tema temas texto tiempo tienda token tokens usuario usuarios valor valores version videos virtual web zona
almacenamiento cualquier cualquiera quieres tienes puedas trabajo trabajos modelo cola colas entorno sistemas instancia instancias recurso recursos
actualiza actualizar actualizaciones activa activar analizar empezar comenzar comprobar configurar configuracion descargar entregas facturacion facturas
internet consola columna columnas fila filas linea lineas limite maximo minimo nivel orden paso pasos paquete precio precios puerto puertos tipo tamano
amigos familia profesores padres alumnos estudiantes socios vecinos restaurante panaderia peluqueria clinica biblioteca gimnasio
mientras fuera dentro arriba abajo casi bien mal solamente automaticamente
abierto barato bueno buena corta corto diferente facil fuerte gratis grande importante larga largo lista listo mejor nuevo nueva nuevos nuevas
pequeno pequena privado privada publica rapido segura seguro sencillo simple vieja viejo
favor gracias hola vale claro dale adelante hazlo de acuerdo credencial credenciales
"""

# Products and tools people name next to a key or a login.
PRODUCTS = """
stripe openai anthropic shopify django laravel rails flask fastapi express nextjs node nodejs react vue angular svelte flutter android ios
github gitlab bitbucket slack discord twilio sendgrid mailgun mailchimp paypal square hubspot salesforce airtable zapier notion
supabase firebase mongodb redis mysql postgres postgresql sqlite prisma aws azure heroku vercel netlify cloudflare terraform jenkins
facebook instagram whatsapp telegram twitter linkedin tiktok youtube spotify microsoft oauth ssh sftp smtp saml jwt
"""

WORDS = frozenset((ENGLISH + SPANISH + PRODUCTS).split())
