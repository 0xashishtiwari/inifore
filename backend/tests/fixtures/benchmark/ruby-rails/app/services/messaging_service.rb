require 'twilio-ruby'

class MessagingService
  def send_sms(to, body)
    client = Twilio::REST::Client.new(ENV['TWILIO_ACCOUNT_SID'], ENV['TWILIO_AUTH_TOKEN'])
    # Official Twilio SDK, actually invoked.
    client.messages.create(from: '+15005550006', to: to, body: body)
  end
end
