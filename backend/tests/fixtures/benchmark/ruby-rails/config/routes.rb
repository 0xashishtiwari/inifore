Rails.application.routes.draw do
  # Framework route definitions: not outbound API calls.
  get '/weather', to: 'weather#current'
  post '/messages', to: 'messages#create'
end
